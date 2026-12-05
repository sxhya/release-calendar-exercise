"""Convert a calendar export (.ics) into schedule/*.yaml.

Nothing is fixed by guessing. The converter
  - recognizes milestone titles in their messy variants ("Alpha 2027.1 EAP2",
    "[Beta Studio] 2027.1 EAP #1", "beta studio 2027.1 eap 4", "... – Release");
  - applies corrections that a person reviewed, from a fixes file, keyed by event UID;
  - applies the skip rule to events marked "SKIPPED:" (later EAPs move up one number);
  - fills in freeze dates by a convention, flagged for the owners to confirm;
  - keeps everything else as it is, so the validator reports remaining problems;
  - writes an adoption map (milestone key -> event UID) so the first sync can take
    over the existing events instead of deleting and recreating them;
  - prints a report of every decision, including events that will be deleted.
"""
from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

import icalendar
import yaml

TITLE_RE = re.compile(
    r"""^\s*
        (?P<skipped>skipped\s*[:\-–—]\s*)?
        \[?\s*(?P<product>[^\]\d]+?)\s*\]?\s+
        (?P<version>\d{4}\.\d+)\s*[-–—:]?\s*
        (?:(?P<eap>eap)\s*\#?\s*(?P<n>\d+)|(?P<release>release))
        \s*$""",
    re.IGNORECASE | re.VERBOSE,
)


@dataclass
class Source:
    uid: str
    title: str
    start: dt.date
    days: int
    timed: bool
    recurring: bool
    description: str


@dataclass
class Entry:
    src: Source
    product: str
    version: str
    kind: str
    n: int | None
    skipped: bool
    original: str = ""          # "Alpha IDE 2027.1 EAP 4" before fixes/renumbering
    notes: list[str] = field(default_factory=list)


@dataclass
class Config:
    products: list[dict]
    fixes: list[dict]
    freeze_eap: int = 2
    freeze_release: int = 5
    timezone: str = "Europe/Berlin"

    @classmethod
    def load(cls, path: Path | None, apply_fixes: bool = True) -> "Config":
        data = yaml.safe_load(path.read_text(encoding="utf-8")) if path else {}
        conv = data.get("freeze_convention") or {}
        return cls(products=data.get("products") or [],
                   fixes=(data.get("fixes") or []) if apply_fixes else [],
                   freeze_eap=conv.get("eap_working_days", 2),
                   freeze_release=conv.get("release_working_days", 5),
                   timezone=data.get("timezone", "Europe/Berlin"))


def working_days_before(d: dt.date, n: int) -> dt.date:
    while n:
        d -= dt.timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def read_ics(path: Path, tz: str) -> list[Source]:
    cal = icalendar.Calendar.from_ical(path.read_bytes())
    zone = ZoneInfo(tz)
    out = []
    for ev in cal.walk("VEVENT"):
        start, end = ev["DTSTART"].dt, ev["DTEND"].dt if "DTEND" in ev else None
        timed = isinstance(start, dt.datetime)
        if timed:
            start_d = start.astimezone(zone).date() if start.tzinfo else start.date()
            end_d = (end.astimezone(zone).date() if end.tzinfo else end.date()) if end else start_d
            days = (end_d - start_d).days + 1
        else:
            start_d = start
            days = (end - start).days if end else 1
        out.append(Source(str(ev["UID"]), str(ev.get("SUMMARY", "")).strip(), start_d, days, timed,
                          "RRULE" in ev, str(ev.get("DESCRIPTION", "")).strip()))
    return sorted(out, key=lambda s: (s.start, s.title))


class Converter:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.aliases: list[tuple[str, str]] = sorted(
            ((a.casefold(), p["id"]) for p in cfg.products for a in [p["name"], *p.get("aliases", [])]),
            key=lambda t: -len(t[0]))
        self.names = {p["id"]: p["name"] for p in cfg.products}
        self.report: dict[str, list[str]] = defaultdict(list)

    def product_of(self, text: str) -> str | None:
        t = " ".join(text.split()).casefold()
        return next((pid for alias, pid in self.aliases if t == alias), None)

    def label(self, product: str, version: str, kind: str, n: int | None) -> str:
        return f"{self.names.get(product, product)} {version} {'EAP ' + str(n) if kind == 'eap' else 'Release'}"

    def parse(self, s: Source) -> Entry | None:
        m = TITLE_RE.match(s.title)
        pid = self.product_of(m["product"]) if m else None
        if not m or not pid:
            why = "recurring event" if s.recurring else "not an EAP or release title"
            self.report["not milestones (the sync will delete them)"].append(f"{s.start}  \"{s.title}\" ({why})")
            return None
        if s.recurring or s.days > 1:
            self.report["not milestones (the sync will delete them)"].append(
                f"{s.start}  \"{s.title}\" (looks like a milestone but is {'recurring' if s.recurring else f'{s.days} days long'})")
            return None
        kind = "eap" if m["eap"] else "release"
        e = Entry(s, pid, m["version"], kind, int(m["n"]) if m["n"] else None, bool(m["skipped"]))
        e.original = self.label(e.product, e.version, e.kind, e.n)
        if s.timed:
            e.notes.append("was a timed event; becomes all-day")
        if s.title != e.original and not e.skipped:
            self.report["titles normalized"].append(f"\"{s.title}\" -> \"{e.original}\"")
        return e

    def apply_fixes(self, entries: list[Entry], sources: list[Source]) -> None:
        by_uid = {e.src.uid: e for e in entries}
        known = {s.uid for s in sources}
        for fx in self.cfg.fixes:
            uid = fx["uid"]
            if uid not in known:
                raise SystemExit(f"fixes file: no event with UID {uid} in the export ({fx.get('title', '')}).")
            if uid not in by_uid:
                raise SystemExit(f"fixes file: event {uid} ({fx.get('title', '')}) is not a milestone, so it can't be fixed.")
            e = by_uid[uid]
            before = self.label(e.product, e.version, e.kind, e.n)
            for k, v in (fx.get("set") or {}).items():
                if k not in ("product", "version", "kind", "n"):
                    raise SystemExit(f"fixes file: can't set '{k}' (allowed: product, version, kind, n).")
                setattr(e, k, str(v) if k != "n" else int(v))
            after = self.label(e.product, e.version, e.kind, e.n)
            self.report["reviewed fixes applied (from the fixes file)"].append(
                f"{e.src.start}  \"{e.src.title}\": {before} -> {after}. Why: {fx.get('why', '(no reason given)')}")
            e.notes.append(f"fixed: was {before}")

    def apply_skips(self, entries: list[Entry]) -> list[Entry]:
        skipped = [e for e in entries if e.skipped]
        kept = [e for e in entries if not e.skipped]
        for s in skipped:
            self.report["skipped EAPs (dropped; the skip rule renumbers later EAPs)"].append(
                f"{s.src.start}  \"{s.src.title}\"" + (f": {s.src.description.splitlines()[0]}" if s.src.description else ""))
        gone = defaultdict(list)
        for s in skipped:
            if s.kind == "eap":
                gone[(s.product, s.version)].append(s.n)
        for e in kept:
            if e.kind != "eap" or (e.product, e.version) not in gone:
                continue
            shift = sum(1 for n in gone[(e.product, e.version)] if n < e.n)
            if shift:
                old = e.n
                e.n -= shift
                self.report["renumbered by the skip rule"].append(
                    f"{e.src.start}  {self.label(e.product, e.version, 'eap', old)} becomes EAP {e.n}")
                e.notes.append(f"renumbered: was EAP {old}")
        return kept

    def convert(self, sources: list[Source]) -> dict[str, list[Entry]]:
        entries = [e for s in sources if (e := self.parse(s))]
        self.apply_fixes(entries, sources)
        entries = self.apply_skips(entries)
        seen: dict[tuple, Entry] = {}
        for e in entries:
            k = (e.product, e.version, e.kind, e.n)
            if k in seen:
                self.report["duplicates (kept both; the validator will reject them until fixed)"].append(
                    f"{e.src.start}  \"{e.src.title}\" duplicates the event of {seen[k].src.start} "
                    f"(\"{seen[k].src.title}\")" + (f"; its description says: {e.src.description.splitlines()[0]!r}"
                                                     if e.src.description else ""))
            seen.setdefault(k, e)
        for e in entries:
            if e.notes and "was a timed event; becomes all-day" in e.notes:
                self.report["timed events made all-day"].append(f"{e.src.start}  \"{e.src.title}\"")
        out: dict[str, list[Entry]] = defaultdict(list)
        for e in entries:
            out[e.product].append(e)
        self.report["freeze dates"].append(
            f"The export has no freeze dates. They were set {self.cfg.freeze_eap} working days before each EAP and "
            f"{self.cfg.freeze_release} before each release, and must be confirmed by the product owners.")
        return out

    def freeze(self, e: Entry) -> dt.date:
        return working_days_before(e.src.start, self.cfg.freeze_eap if e.kind == "eap" else self.cfg.freeze_release)


# ---------------------------------------------------------------- output


def _vkey(v: str):
    try:
        y, n = v.split(".", 1)
        return (int(y), int(n))
    except ValueError:
        return (9999, 0)


def _note_yaml(note: str, indent: str) -> list[str]:
    return [f"{indent}note: |"] + [f"{indent}  {line}".rstrip() for line in note.splitlines()]


def product_yaml(conv: Converter, pid: str, entries: list[Entry]) -> str:
    name = conv.names.get(pid, pid)
    lines = [
        f"# {name}: EAP and release schedule. This file is the single source of truth;",
        "# the release calendar is generated from it. Change it by pull request.",
        "# Format, rules and FAQ (moving, skipping, adding): docs/format.md",
        f"product: {pid}",
        f"name: {name}",
        "versions:",
    ]
    by_version = defaultdict(list)
    for e in entries:
        by_version[e.version].append(e)
    for i, version in enumerate(sorted(by_version, key=_vkey)):
        if i:
            lines.append("")
        lines.append(f'  - version: "{version}"')
        es = by_version[version]
        eaps = sorted((e for e in es if e.kind == "eap"), key=lambda e: (e.n, e.src.start))
        rels = [e for e in es if e.kind == "release"]
        if eaps:
            lines.append("    eaps:")
            for e in eaps:
                if e.src.description:
                    lines += [f"      - n: {e.n}", f"        freeze: {conv.freeze(e)}", f"        date: {e.src.start}"]
                    lines += _note_yaml(e.src.description, "        ")
                else:
                    lines.append(f"      - {{n: {e.n}, freeze: {conv.freeze(e)}, date: {e.src.start}}}")
        for j, e in enumerate(rels):
            if j:   # a duplicate release: write it as a second version entry so the validator sees it
                lines += ["", f'  - version: "{version}"']
            if e.src.description:
                lines += ["    release:", f"      freeze: {conv.freeze(e)}", f"      date: {e.src.start}"]
                lines += _note_yaml(e.src.description, "      ")
            else:
                lines.append(f"    release: {{freeze: {conv.freeze(e)}, date: {e.src.start}}}")
    return "\n".join(lines) + "\n"


def adoption_yaml(conv: Converter, products: dict[str, list[Entry]]) -> str:
    lines = [
        "# Which existing calendar event each milestone came from (milestone key: event UID).",
        "# Used once, by the first sync at cutover (`sync --adopt <this file>`): those events are",
        "# updated in place instead of being deleted and recreated, so links and subscriptions keep working.",
    ]
    seen = set()
    rows = []
    for pid, entries in sorted(products.items()):
        for e in entries:
            key = f"{pid}/{e.version}/{'eap' + str(e.n) if e.kind == 'eap' else 'release'}"
            if key in seen:
                continue
            seen.add(key)
            rows.append((pid, _vkey(e.version), e.kind != "eap", e.n or 0, key, e.src.uid))
    for *_, key, uid in sorted(rows):
        lines.append(f"{key}: {uid}")
    return "\n".join(lines) + "\n"


def format_report(conv: Converter, products: dict[str, list[Entry]], ics: Path) -> str:
    n = sum(len(v) for v in products.values())
    out = [f"Converted {ics}: {n} milestone(s) for {len(products)} product(s).", ""]
    order = ["reviewed fixes applied (from the fixes file)", "skipped EAPs (dropped; the skip rule renumbers later EAPs)",
             "renumbered by the skip rule", "duplicates (kept both; the validator will reject them until fixed)",
             "titles normalized", "timed events made all-day", "not milestones (the sync will delete them)", "freeze dates"]
    for section in order + [s for s in conv.report if s not in order]:
        items = conv.report.get(section)
        if items:
            out.append(f"{section[0].upper()}{section[1:]}:")
            out += [f"  - {i}" for i in items]
            out.append("")
    return "\n".join(out)


def run(ics: Path, fixes: Path | None, out_dir: Path, adoption: Path | None, apply_fixes: bool = True) -> str:
    cfg = Config.load(fixes, apply_fixes)
    conv = Converter(cfg)
    products = conv.convert(read_ics(ics, cfg.timezone))
    out_dir.mkdir(parents=True, exist_ok=True)
    for pid, entries in products.items():
        (out_dir / f"{pid}.yaml").write_text(product_yaml(conv, pid, entries), encoding="utf-8")
    if adoption:
        adoption.parent.mkdir(parents=True, exist_ok=True)
        adoption.write_text(adoption_yaml(conv, products), encoding="utf-8")
    return format_report(conv, products, ics)
