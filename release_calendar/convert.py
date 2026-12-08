"""Convert a calendar export (.ics) into schedule/<product>.yaml.

    python -m release_calendar.convert sample/calendar-export.ics --fixes sample/conversion-fixes.yaml \
        [--no-fixes] [--out schedule] [--adoption sample/adoption.yaml]

The converter recognizes messy milestone titles (EAPs, RCs and releases, of major versions
such as 2027.1 and of updates such as 2027.1.1), applies corrections listed in the fixes
file (by event UID), applies the skip rule to "SKIPPED:" events, fills in freeze dates and
branches by convention, takes each product's repository from the fixes file, and prints a
report of every decision. It does not guess: anything else stays as it is, for the
validator to report.
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

import icalendar
import yaml

from .model import NUMBERED, milestone_key, milestone_label, version_number

TITLE_RE = re.compile(
    r"""^\s*
        (?P<skipped>skipped\s*[:\-–—]\s*)?
        \[?\s*(?P<product>[^\]\d]+?)\s*\]?\s+
        (?P<version>\d{4}\.\d+(?:\.\d+)?)\s*[-–—:]?\s*
        (?:(?:(?P<eap>eap)|(?P<rc>rc|release\s+candidate))\s*\#?\s*(?P<n>\d+)|(?P<release>release))
        \s*$""",
    re.IGNORECASE | re.VERBOSE,
)
NOT_MILESTONES = "not milestones (the sync will delete them)"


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


@dataclass
class Config:
    products: list[dict]
    fixes: list[dict]
    freeze_eap: int = 2
    freeze_rc: int = 2
    freeze_release: int = 5
    timezone: str = "Europe/Berlin"

    @classmethod
    def load(cls, path: Path, apply_fixes: bool = True) -> Config:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        conv = data.get("freeze_convention") or {}
        return cls(products=data["products"],
                   fixes=(data.get("fixes") or []) if apply_fixes else [],
                   freeze_eap=conv.get("eap_working_days", 2),
                   freeze_rc=conv.get("rc_working_days", 2),
                   freeze_release=conv.get("release_working_days", 5),
                   timezone=data.get("timezone", "Europe/Berlin"))


def working_days_before(d: dt.date, n: int) -> dt.date:
    while n:
        d -= dt.timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def read_ics(path: Path, tz: str) -> list[Source]:
    zone = ZoneInfo(tz)
    out = []
    for ev in icalendar.Calendar.from_ical(path.read_bytes()).walk("VEVENT"):
        start = ev["DTSTART"].dt
        end = ev["DTEND"].dt if "DTEND" in ev else start
        timed = isinstance(start, dt.datetime)
        if timed:
            start_d = start.astimezone(zone).date()
            days = (end.astimezone(zone).date() - start_d).days + 1
        else:
            start_d, days = start, max((end - start).days, 1)
        out.append(Source(str(ev["UID"]), str(ev.get("SUMMARY", "")).strip(), start_d, days, timed,
                          "RRULE" in ev, str(ev.get("DESCRIPTION", "")).strip()))
    return sorted(out, key=lambda s: (s.start, s.title))


class Converter:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.names = {p["id"]: p["name"] for p in cfg.products}
        self.products = {p["id"]: p for p in cfg.products}
        self.aliases = {a.casefold(): p["id"] for p in cfg.products for a in [p["name"], *p.get("aliases", [])]}
        self.report: dict[str, list[str]] = defaultdict(list)

    def label(self, product: str, version: str, kind: str, n: int | None) -> str:
        return f"{self.names.get(product, product)} {version} {milestone_label(kind, n)}"

    def branch(self, product: str, version: str) -> str | None:
        """The branch by the product's convention; updates (2027.1.1) share their major version's branch."""
        pattern = self.products.get(product, {}).get("branch_pattern")
        year, minor, update = (version.split(".") + ["0"])[:3]
        return pattern.format(year=year, yy=year[-2:], minor=minor, update=update) if pattern else None

    def parse(self, s: Source) -> Entry | None:
        m = TITLE_RE.match(s.title)
        pid = self.aliases.get(" ".join(m["product"].split()).casefold()) if m else None
        if not pid:
            why = "recurring" if s.recurring else "not an EAP, RC or release title"
            self.report[NOT_MILESTONES].append(f'{s.start}  "{s.title}" ({why})')
            return None
        if s.recurring or s.days > 1:
            self.report[NOT_MILESTONES].append(f'{s.start}  "{s.title}" (milestone title, but recurring or multi-day)')
            return None
        kind = "eap" if m["eap"] else "rc" if m["rc"] else "release"
        e = Entry(s, pid, m["version"], kind, int(m["n"]) if m["n"] else None, bool(m["skipped"]))
        normalized = self.label(e.product, e.version, e.kind, e.n)
        if s.title != normalized and not e.skipped:
            self.report["titles normalized"].append(f'"{s.title}" -> "{normalized}"')
        if s.timed:
            self.report["timed events made all-day"].append(f'{s.start}  "{s.title}"')
        return e

    def apply_fixes(self, entries: list[Entry], sources: list[Source]) -> None:
        by_uid = {e.src.uid: e for e in entries}
        known = {s.uid for s in sources}
        for fx in self.cfg.fixes:
            uid = fx["uid"]
            if uid not in known:
                raise SystemExit(f"fixes file: no event with UID {uid} in the export.")
            if uid not in by_uid:
                raise SystemExit(f"fixes file: event {uid} is not a milestone, so it can't be fixed.")
            e = by_uid[uid]
            before = self.label(e.product, e.version, e.kind, e.n)
            for k, v in (fx.get("set") or {}).items():
                if k not in ("product", "version", "kind", "n"):
                    raise SystemExit(f"fixes file: can't set '{k}' (allowed: product, version, kind, n).")
                setattr(e, k, int(v) if k == "n" else str(v))
            self.report["reviewed fixes"].append(
                f'{e.src.start}  "{e.src.title}": {before} -> {self.label(e.product, e.version, e.kind, e.n)}. '
                f"Why: {' '.join(str(fx.get('why', '?')).split())}")

    def apply_skips(self, entries: list[Entry]) -> list[Entry]:
        """Drop SKIPPED events; later EAPs (RCs) of the same version move up one number per skipped EAP (RC)."""
        skipped = defaultdict(list)
        for e in entries:
            if e.skipped:
                self.report["skipped milestones (dropped)"].append(f'{e.src.start}  "{e.src.title}"')
                if e.kind in NUMBERED:
                    skipped[(e.product, e.version, e.kind)].append(e.n)
        kept = [e for e in entries if not e.skipped]
        for e in kept:
            shift = sum(1 for n in skipped[(e.product, e.version, e.kind)] if e.kind in NUMBERED and n < e.n)
            if shift:
                self.report["renumbered by the skip rule"].append(
                    f"{e.src.start}  {self.label(e.product, e.version, e.kind, e.n)} becomes "
                    f"{NUMBERED[e.kind]} {e.n - shift}")
                e.n -= shift
        return kept

    def convert(self, sources: list[Source]) -> dict[str, list[Entry]]:
        entries = [e for s in sources if (e := self.parse(s))]
        self.apply_fixes(entries, sources)
        entries = self.apply_skips(entries)
        seen: dict[tuple, Entry] = {}
        for e in entries:
            k = (e.product, e.version, e.kind, e.n)
            if k in seen:
                first_line = e.src.description.splitlines()[0] if e.src.description else ""
                self.report["duplicates (kept both; the validator rejects them)"].append(
                    f'{e.src.start}  "{e.src.title}" duplicates the event of {seen[k].src.start}'
                    + (f"; its description says: {first_line!r}" if first_line else ""))
            seen.setdefault(k, e)
        self.report["freeze dates"].append(
            f"Not in the export: set {self.cfg.freeze_eap} working days before each EAP, {self.cfg.freeze_rc} "
            f"before each RC and {self.cfg.freeze_release} before each release. "
            "To be confirmed by the product owners.")
        self.report["repositories and branches"].append(
            "Not in the export: repositories from the fixes file; branches by each product's convention "
            f"({', '.join(pid + ': ' + str(p.get('branch_pattern')) for pid, p in self.products.items())}), "
            "updates on their "
            "major version's branch. To be confirmed by the product owners.")
        out: dict[str, list[Entry]] = defaultdict(list)
        for e in entries:
            out[e.product].append(e)
        return out

    def freeze(self, e: Entry) -> dt.date:
        days = {"eap": self.cfg.freeze_eap, "rc": self.cfg.freeze_rc}.get(e.kind, self.cfg.freeze_release)
        return working_days_before(e.src.start, days)


def _version_key(v: str) -> tuple[int, int, int]:
    return version_number(v) or (9999, 0, 0)   # malformed versions go last; the validator reports them


KIND_ORDER = {"eap": 0, "rc": 1, "release": 2}


def _milestone_yaml(conv: Converter, e: Entry, indent: str, first: str) -> list[str]:
    fields = ([f"n: {e.n}"] if e.kind in NUMBERED else []) + [f"freeze: {conv.freeze(e)}", f"date: {e.src.start}"]
    if not e.src.description:
        return [f"{indent}{first}{{{', '.join(fields)}}}"]
    pad = indent + " " * len(first)
    lines = [f"{indent}{first}{fields[0]}"] + [f"{pad}{f}" for f in fields[1:]] + [f"{pad}note: |"]
    return lines + [f"{pad}  {line}".rstrip() for line in e.src.description.splitlines()]


def product_yaml(conv: Converter, pid: str, entries: list[Entry]) -> str:
    lines = [f"# {conv.names[pid]} release schedule. Change it by pull request; the calendar is generated from it.",
             "# Format and FAQ: docs/1-schedule.md",
             f"product: {pid}", f"name: {conv.names[pid]}"]
    if repo := conv.products[pid].get("repository"):
        lines.append(f"repository: {repo}")
    lines.append("versions:")
    by_version = defaultdict(list)
    for e in entries:
        by_version[e.version].append(e)
    for i, version in enumerate(sorted(by_version, key=_version_key)):
        es = by_version[version]
        releases = [e for e in es if e.kind == "release"]
        branch = conv.branch(pid, version)
        head = [f'  - version: "{version}"'] + ([f'    branch: "{branch}"'] if branch else [])
        lines += ([""] if i else []) + head
        for kind in NUMBERED:
            numbered = sorted((e for e in es if e.kind == kind), key=lambda e: (e.n, e.src.start))
            if numbered:
                lines.append(f"    {kind}s:")
                for e in numbered:
                    lines += _milestone_yaml(conv, e, "      ", "- ")
        for j, e in enumerate(releases):
            if j:   # a duplicate release becomes a second entry, so the validator sees it
                lines += [""] + head
            lines += _milestone_yaml(conv, e, "    ", "release: ") if not e.src.description else \
                ["    release:"] + _milestone_yaml(conv, e, "      ", "")
    return "\n".join(lines) + "\n"


def adoption_yaml(products: dict[str, list[Entry]]) -> str:
    lines = ["# Milestone key -> UID of the calendar event it came from.",
             "# Used once, by the first sync at cutover, to update those events instead of recreating them."]
    rows = {}
    for pid, entries in products.items():
        for e in entries:
            key = milestone_key(pid, e.version, e.kind, e.n)
            rows.setdefault(key, (pid, _version_key(e.version), KIND_ORDER[e.kind], e.n or 0, e.src.uid))
    for key, (*_, uid) in sorted(rows.items(), key=lambda kv: kv[1]):
        lines.append(f"{key}: {uid}")
    return "\n".join(lines) + "\n"


def format_report(conv: Converter, products: dict[str, list[Entry]]) -> str:
    n = sum(len(v) for v in products.values())
    out = [f"{n} milestone(s) for {len(products)} product(s).", ""]
    order = ["reviewed fixes", "skipped milestones (dropped)", "renumbered by the skip rule",
             "duplicates (kept both; the validator rejects them)", "titles normalized",
             "timed events made all-day", NOT_MILESTONES, "freeze dates", "repositories and branches"]
    for section in sorted(conv.report, key=lambda s: order.index(s) if s in order else len(order)):
        out += [f"{section[0].upper()}{section[1:]}:"] + [f"  - {i}" for i in conv.report[section]] + [""]
    return "\n".join(out)


def run(ics: Path, fixes: Path, out_dir: Path, adoption: Path | None = None, apply_fixes: bool = True) -> str:
    cfg = Config.load(fixes, apply_fixes)
    conv = Converter(cfg)
    products = conv.convert(read_ics(ics, cfg.timezone))
    out_dir.mkdir(parents=True, exist_ok=True)
    for pid, entries in products.items():
        (out_dir / f"{pid}.yaml").write_text(product_yaml(conv, pid, entries), encoding="utf-8")
    if adoption:
        adoption.write_text(adoption_yaml(products), encoding="utf-8")
    return format_report(conv, products)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m release_calendar.convert", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ics")
    ap.add_argument("--fixes", required=True, help="products, title aliases and reviewed fixes")
    ap.add_argument("--no-fixes", action="store_true", help="ignore the fixes, to see the raw problems")
    ap.add_argument("--out", default="schedule")
    ap.add_argument("--adoption", help="also write the adoption map (milestone key -> event UID)")
    a = ap.parse_args(argv)
    print(run(Path(a.ics), Path(a.fixes), Path(a.out), Path(a.adoption) if a.adoption else None, not a.no_fixes))
    return 0


if __name__ == "__main__":
    sys.exit(main())
