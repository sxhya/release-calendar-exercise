"""Business-rule checks for the schedule.

    python -m release_calendar.validate [--schedule schedule] [--base-ref origin/main] [--teamcity]

Prints every problem with file:line, what is wrong and how to fix it, and exits 1
if there is any error. Warnings don't fail the check.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

from .model import DOC, NUMBERED, Milestone, Problem, Product, Schedule, Version, load_schedule

RULES = {
    "yaml": "Valid YAML without duplicate fields",
    "structure": "Required fields present, no unknown fields, valid dates",
    "version-format": "Versions are quoted strings of the form YEAR.N, or YEAR.N.U for an update",
    "duplicate-product": "Each product ID and name is used once",
    "duplicate-version": "Each version appears once per product",
    "version-year": "A version's dates are within a year of its version year",
    "release-missing": "Every version has a release",
    "eap-numbering": "EAP numbers run 1..N without gaps or duplicates, in order",
    "rc-numbering": "RC numbers run 1..N without gaps or duplicates, in order",
    "milestone-order": "Freeze before publication; EAPs, then RCs, then the release, each in order",
    "version-order": "Major versions are released in order; updates in order, after their major version",
    "release-conflict": "No two releases of the same product on the same day",
    "same-day": "No two milestones of the same product on the same day (warning)",
    "weekend": "Nothing is frozen or published on a weekend (warning)",
    "history": "Milestones already published are not changed, removed or added",
    "product-name": "A product is renamed only when the change confirms it with renamed_from",
}
def skip_rule(kind: str) -> str:
    k = NUMBERED[kind]
    return (f"{k} numbers must run 1, 2, 3... without gaps. To skip an {k}, give it the dates of the next one "
            f"and so on, then delete the last {k}; to skip the last {k}, just delete it. See {DOC}#faq.")



class _Checker:
    def __init__(self):
        self.problems: list[Problem] = []
        self.skip: set[int] = set()                  # versions whose own error makes further checks noise
        self.suspect: list[tuple[Product, Version]] = []   # versions with a likely typo in the number

    def add(self, rule: str, p: Product, line: int | None, msg: str, hint: str = "", severity: str = "error"):
        self.problems.append(Problem(rule, p.file, line, msg, hint, severity))

    def products(self, products: list[Product]) -> None:
        ids: dict[str, Product] = {}
        names: dict[str, Product] = {}
        for p in products:
            if p.id in ids:
                self.add("duplicate-product", p, p.line, f"product ID '{p.id}' is also used in {ids[p.id].file}.",
                         "Each product has exactly one file.")
            if p.name.casefold() in names:
                self.add("duplicate-product", p, p.line,
                         f"product name '{p.name}' is also used in {names[p.name.casefold()].file}.",
                         "Event titles start with the product name, so two products can't share it.")
            ids.setdefault(p.id, p)
            names.setdefault(p.name.casefold(), p)

    def product(self, p: Product) -> None:
        self.duplicates(p)
        for v in p.versions:
            if id(v) not in self.skip:
                self.version_year(p, v)
        for v in p.versions:
            if id(v) not in self.skip:
                self.release_missing(p, v)
                for kind in NUMBERED:
                    self.numbering(p, v, kind)
                self.milestone_order(p, v)
        self.version_order(p)
        self.same_day(p)
        self.weekends(p)

    def duplicates(self, p: Product) -> None:
        first: dict[str, Version] = {}
        for v in p.versions:
            f = first.setdefault(v.version, v)
            if f is v:
                continue
            self.skip.add(id(v))
            d1, d2 = (x.release.date if x.release else None for x in (f, v))
            msg = (f"{p.name} {v.version} is released twice on {d1}" if d1 and d1 == d2
                   else f"{p.name} {v.version} is listed twice")
            self.add("duplicate-version", p, v.line, f"{msg} (lines {f.line} and {v.line}).",
                     "Each version appears once per product. If this entry belongs to another product, "
                     "move it to that product's file; if it's a copy, delete it.")

    def version_year(self, p: Product, v: Version) -> None:
        number = v.number()
        if not number:
            return
        year, minor, update = number
        m = next((m for m in v.milestones if m.date and abs(m.date.year - year) > 1), None)
        if not m:
            return
        self.skip.add(id(v))
        self.suspect.append((p, v))
        guess = next((o for o in p.versions if o is not v and o.number()
                      and o.number()[1:] == (minor, update) and abs(m.date.year - o.number()[0]) <= 1), None)
        if guess:
            kind = m.kind if m.kind in NUMBERED else "eap"
            have = ", ".join(str(e.n) for e in guess.numbered(kind) if e.n) or "none"
            hint = f"Did you mean {guess.version}? It has {NUMBERED[kind]}s {have}. Move this {m.label} there."
        else:
            hint = (f"Did you mean {m.date.year}.{minor}{f'.{update}' if update else ''}? "
                    "Fix the version, or the date if the version is right.")
        self.add("version-year", p, m.line, f"{p.title(v, m)} is dated {m.date}, far from version year {year}.",
                 hint + " Other checks of this version are skipped until this is fixed.")

    def release_missing(self, p: Product, v: Version) -> None:
        if v.release is None:
            self.add("release-missing", p, v.line, f"{p.name} {v.version} has no release.",
                     "Add 'release: {freeze: ..., date: ...}', or delete the version if it was cancelled.")

    def numbering(self, p: Product, v: Version, kind: str) -> None:
        """EAPs or RCs of one version: numbered 1..N, no gaps or duplicates, listed in order."""
        where, k, rule, items = f"{p.name} {v.version}", NUMBERED[kind], f"{kind}-numbering", v.numbered(kind)
        seen: dict[int, Milestone] = {}
        for e in items:
            if e.n is None:
                continue
            if e.n in seen:
                self.add(rule, p, e.line,
                         f"{where}: {k} {e.n} appears twice (lines {seen[e.n].line} and {e.line}).",
                         f"Each {k} number is used once.")
            seen.setdefault(e.n, e)
        if not seen:
            return
        numbers = sorted(seen)
        gaps = []
        if numbers[0] != 1:
            gaps.append((seen[numbers[0]], f"{k} numbers start at {numbers[0]}; the first {k} must be {k} 1",
                         range(1, numbers[0])))
        gaps += [(seen[b], f"{k} numbers jump from {a} to {b}", range(a + 1, b))
                 for a, b in zip(numbers, numbers[1:]) if b != a + 1]
        for e, msg, missing in gaps:
            hint = skip_rule(kind)
            for sp, sv in self.suspect:
                n = next((x.n for x in sv.numbered(kind) if sp is p and x.n in missing), None)
                if n:
                    hint += f"\nNote: {sv.version} has an {k} {n}; if '{sv.version}' is a typo for {v.version}, " \
                            "fixing it closes this gap."
            self.add(rule, p, e.line, f"{where}: {msg}.", hint)
        listed = [e.n for e in items if e.n is not None]
        if listed != sorted(listed) and len(listed) == len(set(listed)):
            self.add(rule, p, items[0].line,
                     f"{where}: {k}s are not listed in number order ({', '.join(map(str, listed))}).",
                     f"List them as {k} 1, {k} 2, ...")

    def milestone_order(self, p: Product, v: Version) -> None:
        for m in v.milestones:
            if m.freeze and m.date and m.freeze >= m.date:
                self.add("milestone-order", p, m.line,
                         f"{p.title(v, m)}: freeze {m.freeze} is not before the publication date {m.date}.",
                         "The build is cut on the freeze date and published on 'date'.")
        ordered = [m for kind in NUMBERED for m in sorted((e for e in v.numbered(kind) if e.n is not None),
                                                          key=lambda e: e.n)] + ([v.release] if v.release else [])
        for prev, cur in zip(ordered, ordered[1:]):
            if prev.date and cur.date and cur.date <= prev.date:
                if cur.kind == "release":
                    hint = f"The release comes after all EAPs and RCs: move it, or skip {prev.label} (see {DOC}#faq)."
                elif cur.kind != prev.kind:
                    hint = f"RCs come after all EAPs: move {cur.label}, or skip {prev.label} (see {DOC}#faq)."
                else:
                    hint = f"{NUMBERED[cur.kind]}s are published in number order."
                self.add("milestone-order", p, cur.line,
                         f"{p.title(v, cur)} ({cur.date}) is not after {prev.label} ({prev.date}).", hint)
            elif prev.freeze and cur.freeze and cur.freeze <= prev.freeze:
                self.add("milestone-order", p, cur.line,
                         f"{p.title(v, cur)}: freeze {cur.freeze} is not after the freeze of {prev.label} "
                         f"({prev.freeze}).", "Each build is cut after the previous one.")

    def version_order(self, p: Product) -> None:
        """Major versions ship in order, and so do the updates of one major version, after it. An update of an
        older major version (2026.3.2) may ship after a newer major version (2027.1)."""
        released = sorted((v for v in p.versions
                           if id(v) not in self.skip and v.number() and v.release and v.release.date),
                          key=Version.number)
        by_date: dict[dt.date, list[Version]] = defaultdict(list)
        for v in released:
            by_date[v.release.date].append(v)
        for d, vs in sorted(by_date.items()):
            for a, b in zip(vs, vs[1:]):
                self.add("release-conflict", p, b.release.line,
                         f"{p.name} {a.version} and {b.version} are both released on {d}.",
                         "A product ships one release per day. Move one of them.")
        majors = [v for v in released if v.number()[2] == 0]
        lines: dict[tuple[int, int], list[Version]] = defaultdict(list)
        for v in released:
            lines[v.major].append(v)
        for seq, hint in [(majors, "Major versions are released in version order.")] + \
                [(vs, "An update is released after its major version and the updates before it.")
                 for vs in lines.values()]:
            for a, b in zip(seq, seq[1:]):
                if b.release.date < a.release.date:
                    self.add("version-order", p, b.release.line,
                             f"{p.name} {b.version} is released on {b.release.date}, before {a.version} "
                             f"({a.release.date}).", hint)

    def same_day(self, p: Product) -> None:
        by_date: dict[dt.date, list[tuple[Version, Milestone]]] = defaultdict(list)
        for v in p.versions:
            if id(v) not in self.skip:
                for m in v.milestones:
                    if m.date:
                        by_date[m.date].append((v, m))
        for d, items in sorted(by_date.items()):
            if len(items) > 1 and not all(m.kind == "release" for _, m in items):
                names = " and ".join(f"{v.version} {m.label}" for v, m in items)
                self.add("same-day", p, items[-1][1].line, f"{p.name}: {names} are published on the same day, {d}.",
                         "Allowed, but usually a mistake.", severity="warning")

    def weekends(self, p: Product) -> None:
        for v in p.versions:
            for m in v.milestones:
                for what, d in (("published", m.date), ("frozen", m.freeze)):
                    if d and d.weekday() >= 5:
                        self.add("weekend", p, m.line, f"{p.title(v, m)} is {what} on a {d:%A}, {d}.",
                                 "Allowed, but nobody may be around. Move it to a working day unless intended.",
                                 severity="warning")


def check_history(head: Schedule, base: Schedule, today: dt.date) -> list[Problem]:
    """Milestones dated before today must be identical on the base branch and in the change."""
    def index(s: Schedule):
        out = {}
        for p, v, m in s.milestones():
            out.setdefault(p.key(v, m), (p, v, m))
        return out

    problems = []
    hi, bi = index(head), index(base)
    files = {p.id: p.file for p in head.products}
    restore = "The schedule is also the record of what was released. Restore the entry as it is on the base branch."
    for key, (bp, bv, bm) in bi.items():
        if not bm.date or bm.date >= today:
            continue
        what = f"{bp.title(bv, bm)}, published on {bm.date},"
        if key not in hi:
            problems.append(Problem("history", files.get(bp.id, bp.file), None, f"{what} was removed.", restore))
        elif (hi[key][2].date, hi[key][2].freeze) != (bm.date, bm.freeze):
            hm = hi[key][2]
            problems.append(Problem("history", hi[key][0].file, hm.line,
                                    f"{what} had its dates changed (freeze {bm.freeze} -> {hm.freeze}, "
                                    f"date {bm.date} -> {hm.date}).", restore))
    for key, (hp, hv, hm) in hi.items():
        if not hm.date or hm.date >= today:
            continue
        old = bi.get(key)
        if old and old[2].date and old[2].date < today:
            continue   # compared above
        if not old or (old[2].date, old[2].freeze) != (hm.date, hm.freeze):
            problems.append(Problem("history", hp.file, hm.line,
                                    f"{hp.title(hv, hm)} is dated {hm.date}, which is in the past (today is {today}).",
                                    "New or moved milestones must be dated today or later."))
    return problems


def check_names(head: Schedule, base: Schedule) -> list[Problem]:
    """A product's name differs from the base branch only if renamed_from names the base branch's name."""
    old = {p.id: p.name for p in base.products}
    problems = []
    for p in head.products:
        was = old.get(p.id)
        if was is None or p.name == was or p.renamed_from == was:
            continue
        msg = f"product name changed from '{was}' to '{p.name}'"
        if p.renamed_from:
            msg += f", but renamed_from says '{p.renamed_from}'"
        n = sum(len(v.milestones) for v in p.versions)
        problems.append(Problem("product-name", p.file, p.name_line, msg + ".",
                                f"Event titles start with the product name, so this retitles all {n} of its events. "
                                f"If it's a typo, change it back to '{was}'. If the rename is intended, confirm it "
                                f"by adding the line: renamed_from: {was}"))
    return problems


def validate(schedule: Schedule, load_problems: list[Problem] | None = None, *,
             base: Schedule | None = None, today: dt.date | None = None) -> list[Problem]:
    c = _Checker()
    c.problems += load_problems or []
    c.products(schedule.products)
    for p in schedule.products:
        c.product(p)
    if base is not None:
        c.problems += check_names(schedule, base)
        if today is not None:
            c.problems += check_history(schedule, base, today)
    return sorted(c.problems, key=lambda x: (x.file, x.line or 0, x.severity != "error"))


def errors(problems: list[Problem]) -> list[Problem]:
    return [p for p in problems if p.severity == "error"]


def today(tz: str = "Europe/Berlin") -> dt.date:
    return dt.datetime.now(ZoneInfo(tz)).date()


def schedule_at(ref: str, path: str) -> Path | None:
    """Extract <path>/*.yaml at a git ref into a temporary directory; None if the ref has no such directory."""
    ls = subprocess.run(["git", "ls-tree", "--name-only", f"{ref}:{path}"], capture_output=True, text=True)
    if ls.returncode:
        if "Not a valid object name" in ls.stderr or "not a tree object" in ls.stderr:
            return None
        raise SystemExit(f"can't read {path}/ at {ref}: {ls.stderr.strip()}")
    out = Path(tempfile.mkdtemp(prefix="schedule-base-"))
    for name in ls.stdout.split():
        if name.endswith(".yaml"):
            (out / name).write_bytes(subprocess.run(["git", "show", f"{ref}:{path}/{name}"],
                                                    check=True, capture_output=True).stdout)
    return out


def load_and_validate(schedule_dir: Path, base_ref: str | None = None, on: dt.date | None = None):
    schedule, problems = load_schedule(schedule_dir, Path.cwd())
    base = None
    if base_ref:
        base_dir = schedule_at(base_ref, os.path.relpath(schedule_dir.resolve(), Path.cwd()))
        if base_dir is None:
            print(f"note: {base_ref} has no {schedule_dir}/, so the history and product-name checks are skipped.")
        else:
            base = load_schedule(base_dir)[0]
    return schedule, validate(schedule, problems, base=base, today=on or today())


def teamcity_report(problems: list[Problem]) -> None:
    """One TeamCity test per rule; a rule with errors fails, with the messages as details."""
    def esc(s: str) -> str:
        for a, b in (("|", "||"), ("'", "|'"), ("\n", "|n"), ("\r", "|r"), ("[", "|["), ("]", "|]")):
            s = s.replace(a, b)
        return s

    print("##teamcity[testSuiteStarted name='schedule']")
    for rule, title in RULES.items():
        name = esc(f"{rule}: {title}")
        errs = [p.format() for p in problems if p.rule == rule and p.severity == "error"]
        print(f"##teamcity[testStarted name='{name}']")
        if errs:
            print(f"##teamcity[testFailed name='{name}' message='{len(errs)} error(s)' details='{esc(chr(10).join(errs))}']")
        print(f"##teamcity[testFinished name='{name}']")
    print("##teamcity[testSuiteFinished name='schedule']")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m release_calendar.validate", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--schedule", default="schedule")
    ap.add_argument("--base-ref", help="git ref to compare with for the history check, e.g. origin/main")
    ap.add_argument("--today", type=dt.date.fromisoformat, help="pretend today is YYYY-MM-DD")
    ap.add_argument("--teamcity", action="store_true", help="also report each rule as a TeamCity test")
    a = ap.parse_args(argv)

    schedule, problems = load_and_validate(Path(a.schedule), a.base_ref, a.today)
    if a.teamcity:
        teamcity_report(problems)
    for p in problems:
        print(p.format() + "\n")
    errs = errors(problems)
    n = sum(1 for _ in schedule.milestones())
    print(f"{'OK: ' if not problems else ''}{len(schedule.products)} product(s), {n} milestone(s): "
          f"{len(errs)} error(s), {len(problems) - len(errs)} warning(s).")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
