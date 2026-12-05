"""Business-rule checks for the schedule.

Every rule has a stable ID (Problem.rule). Messages name the product, version and
milestone, say what is wrong and how to fix it. All problems are collected in one
run; errors fail the check, warnings don't.
"""
from __future__ import annotations

import datetime as dt
from collections import defaultdict

from .model import FORMAT_DOC, VERSION_RE, Milestone, Problem, Product, Schedule, Version

# Rule IDs, in the order they are documented in docs/format.md. Used to report
# passing rules to TeamCity as passing tests.
RULES = {
    "yaml": "File is valid YAML without duplicate fields",
    "structure": "Required fields present, no unknown fields, valid dates",
    "version-format": "Versions are quoted strings of the form YEAR.N",
    "duplicate-product": "Each product ID and name is used once",
    "duplicate-version": "Each version appears once per product",
    "version-year": "A version's dates are within a year of its version year",
    "release-missing": "Every version has a release",
    "eap-numbering": "EAP numbers run 1..N without gaps or duplicates, in order",
    "milestone-order": "Freeze before publication; EAPs in order; release after the last EAP",
    "version-order": "A product's versions are released in version order",
    "release-conflict": "No two releases of the same product on the same day",
    "same-day": "No two milestones of the same product on the same day (warning)",
    "weekend": "Nothing is frozen or published on a weekend (warning)",
    "history": "Milestones already published are not changed, removed or added",
}

SKIP_DOC = f"{FORMAT_DOC}#skipping-an-eap"


def _fmt(d: dt.date) -> str:
    return f"{d.isoformat()} ({d.strftime('%a')})"


class _Checker:
    def __init__(self, schedule: Schedule):
        self.schedule = schedule
        self.problems: list[Problem] = []
        # Versions whose own problem makes further checks misleading (typo in the version, duplicates).
        self.skip: set[int] = set()
        self.suspect: dict[int, tuple[Product, Version]] = {}

    def add(self, rule: str, p: Product, line: int | None, msg: str, hint: str = "", severity: str = "error"):
        self.problems.append(Problem(rule, p.file, line, msg, hint, severity))

    # ------------------------------------------------------------ cross-product

    def products(self) -> None:
        seen_id: dict[str, Product] = {}
        seen_name: dict[str, Product] = {}
        for p in self.schedule.products:
            if p.id in seen_id:
                self.add("duplicate-product", p, p.line,
                         f"product ID '{p.id}' is also used in {seen_id[p.id].file}.",
                         "Each product has exactly one file, and its ID is unique.")
            seen_id.setdefault(p.id, p)
            key = p.name.casefold()
            if key in seen_name and seen_name[key] is not p:
                self.add("duplicate-product", p, p.line,
                         f"product name '{p.name}' is also used in {seen_name[key].file}.",
                         "Calendar event titles start with the name, so two products can't share it.")
            seen_name.setdefault(key, p)

    # ------------------------------------------------------------ per product

    def product(self, p: Product) -> None:
        self.duplicates(p)
        for v in p.versions:
            if id(v) not in self.skip:
                self.version_year(p, v)
        for v in p.versions:
            if id(v) in self.skip:
                continue
            self.release_missing(p, v)
            self.eap_numbering(p, v)
            self.milestone_order(p, v)
        self.version_order(p)
        self.same_day(p)
        self.weekends(p)

    def duplicates(self, p: Product) -> None:
        first: dict[str, Version] = {}
        for v in p.versions:
            if v.version not in first:
                first[v.version] = v
                continue
            f = first[v.version]
            self.skip.add(id(v))
            d1 = f.release.date if f.release else None
            d2 = v.release.date if v.release else None
            if d1 and d1 == d2:
                msg = f"{p.name} {v.version} is released twice on {d1} (lines {f.line} and {v.line})."
            else:
                msg = f"{p.name} {v.version} is listed twice (lines {f.line} and {v.line})."
            self.add("duplicate-version", p, v.line, msg,
                     "Each version appears once per product. If this entry belongs to another product, "
                     "move it to that product's file; if it's a copy, delete it.")

    def version_year(self, p: Product, v: Version) -> None:
        key = v.key_tuple()
        if not key:
            return
        year, minor = key
        for m in v.milestones:
            if m.date and abs(m.date.year - year) > 1:
                break
        else:
            return
        self.skip.add(id(v))
        self.suspect[id(v)] = (p, v)
        guess = None
        for other in p.versions:
            ok = other.key_tuple()
            if other is not v and ok and abs(m.date.year - ok[0]) <= 1 and ok[1] == minor:
                guess = other
                break
        if guess:
            eaps = ", ".join(str(e.n) for e in guess.eaps if e.n) or "none"
            hint = (f"Did you mean {guess.version}? It has EAPs {eaps}. "
                    f"Move this {m.label} there and delete the {v.version} entry.")
        else:
            hint = f"Did you mean {m.date.year}.{minor}? Fix the version, or the date if the version is right."
        self.add("version-year", p, m.line,
                 f"{p.title(v, m)} is dated {m.date}, far from version year {year}.",
                 hint + " (Other checks of this version are skipped until this is fixed.)")

    def release_missing(self, p: Product, v: Version) -> None:
        if v.release is None:
            self.add("release-missing", p, v.line, f"{p.name} {v.version} has no release.",
                     "Add 'release: {freeze: YYYY-MM-DD, date: YYYY-MM-DD}'. "
                     "If the version was cancelled, delete the whole version entry.")

    def eap_numbering(self, p: Product, v: Version) -> None:
        ns = [e.n for e in v.eaps if e.n is not None]
        if not ns:
            return
        where = f"{p.name} {v.version}"
        seen: dict[int, Milestone] = {}
        for e in v.eaps:
            if e.n is None:     # invalid number, already reported by the loader
                continue
            if e.n in seen:
                self.add("eap-numbering", p, e.line,
                         f"{where}: EAP {e.n} appears twice (lines {seen[e.n].line} and {e.line}).",
                         "Each EAP number is used once. Renumber or delete one of them.")
            seen.setdefault(e.n, e)
        rule = ("EAP numbers must run 1, 2, 3... without gaps. To skip an EAP, give it the dates of the "
                "next one and so on, then delete the last EAP; to skip the last EAP, just delete it. "
                f"See {SKIP_DOC}.")
        uniq = sorted(seen)
        gaps = []
        if uniq[0] != 1:
            gaps.append((seen[uniq[0]], f"{where}: EAP numbers start at {uniq[0]}; the first EAP must be EAP 1.",
                         list(range(1, uniq[0]))))
        for a, b in zip(uniq, uniq[1:]):
            if b != a + 1:
                gaps.append((seen[b], f"{where}: EAP numbers jump from {a} to {b}.", list(range(a + 1, b))))
        for e, msg, missing in gaps:
            hint = rule
            for sp, sv in self.suspect.values():
                if sp is p and any(x.n in missing for x in sv.eaps):
                    n = next(x.n for x in sv.eaps if x.n in missing)
                    hint += f"\nNote: {sv.version} has an EAP {n}. If '{sv.version}' is a typo for {v.version}, fixing it closes this gap."
            self.add("eap-numbering", p, e.line, msg, hint)
        if ns != sorted(ns) and len(ns) == len(set(ns)):
            self.add("eap-numbering", p, v.eaps[0].line, f"{where}: EAPs are not listed in number order ({', '.join(map(str, ns))}).",
                     "List them as EAP 1, EAP 2, ... so the file reads like the schedule.")

    def milestone_order(self, p: Product, v: Version) -> None:
        for m in v.milestones:
            if m.freeze and m.date and m.freeze >= m.date:
                self.add("milestone-order", p, m.line,
                         f"{p.title(v, m)}: freeze {m.freeze} is not before the publication date {m.date}.",
                         "The build is cut on the freeze date and published on 'date', so the freeze comes first.")
        ordered = sorted((e for e in v.eaps if e.n is not None), key=lambda e: e.n)
        if v.release:
            ordered.append(v.release)
        for prev, cur in zip(ordered, ordered[1:]):
            if prev.date and cur.date and cur.date <= prev.date:
                if cur.kind == "release":
                    hint = (f"The release comes after all EAPs. Move the release later, or skip {prev.label} "
                            f"(see {SKIP_DOC}).")
                else:
                    hint = "EAPs are published in number order. Swap their dates or numbers."
                self.add("milestone-order", p, cur.line,
                         f"{p.title(v, cur)} ({cur.date}) is not after {prev.label} ({prev.date}).", hint)
            elif prev.freeze and cur.freeze and cur.freeze <= prev.freeze:
                self.add("milestone-order", p, cur.line,
                         f"{p.title(v, cur)}: freeze {cur.freeze} is not after the freeze of {prev.label} ({prev.freeze}).",
                         "Each milestone's build is cut after the previous one's.")

    def version_order(self, p: Product) -> None:
        rel = [(v.key_tuple(), v) for v in p.versions
               if id(v) not in self.skip and v.key_tuple() and v.release and v.release.date]
        rel.sort(key=lambda t: t[0])
        for (_, a), (_, b) in zip(rel, rel[1:]):
            if b.release.date == a.release.date:
                self.add("release-conflict", p, b.release.line,
                         f"{p.name} {a.version} and {b.version} are both released on {b.release.date}.",
                         "A product ships one release per day. Move one of them, "
                         "or check that both entries really belong to this product.")
            elif b.release.date < a.release.date:
                self.add("version-order", p, b.release.line,
                         f"{p.name} {b.version} is released on {b.release.date}, before {a.version} ({a.release.date}).",
                         "Versions are released in version order. Check the dates, or the version numbers.")

    def same_day(self, p: Product) -> None:
        by_date: dict[dt.date, list[tuple[Version, Milestone]]] = defaultdict(list)
        for v in p.versions:
            if id(v) in self.skip:
                continue
            for m in v.milestones:
                if m.date:
                    by_date[m.date].append((v, m))
        for d, items in sorted(by_date.items()):
            if len(items) < 2 or all(m.kind == "release" for _, m in items):
                continue   # release-vs-release is reported as release-conflict
            names = " and ".join(f"{v.version} {m.label}" for v, m in items)
            self.add("same-day", p, items[-1][1].line, f"{p.name}: {names} are published on the same day, {d}.",
                     "This is allowed, but usually a mistake. Check the dates.", severity="warning")

    def weekends(self, p: Product) -> None:
        for v in p.versions:
            for m in v.milestones:
                for field, d in (("published", m.date), ("frozen", m.freeze)):
                    if d and d.weekday() >= 5:
                        self.add("weekend", p, m.line, f"{p.title(v, m)} is {field} on a {d.strftime('%A')}, {d}.",
                                 "Allowed, but nobody may be around. Move it to a working day unless that's intended.",
                                 severity="warning")


def _index(schedule: Schedule) -> dict[str, tuple[Product, Version, Milestone]]:
    out = {}
    for p, v, m in schedule.milestones():
        out.setdefault(p.key(v, m), (p, v, m))
    return out


def check_history(head: Schedule, base: Schedule, today: dt.date) -> list[Problem]:
    """Published milestones (date before today) must be identical in base and head."""
    problems = []
    hi, bi = _index(head), _index(base)
    files = {p.id: p.file for p in head.products}
    restore = "The schedule is also the record of what was released. Restore the entry as it is on the base branch."
    for key, (bp, bv, bm) in bi.items():
        if not bm.date or bm.date >= today:
            continue
        what = f"{bp.title(bv, bm)}, published on {bm.date},"
        if key not in hi:
            problems.append(Problem("history", files.get(bp.id, bp.file), None, f"{what} was removed.", restore))
            continue
        hp, hv, hm = hi[key]
        if (hm.date, hm.freeze) != (bm.date, bm.freeze):
            problems.append(Problem("history", hp.file, hm.line,
                                    f"{what} had its dates changed (freeze {bm.freeze} -> {hm.freeze}, date {bm.date} -> {hm.date}).",
                                    restore))
    for key, (hp, hv, hm) in hi.items():
        if not hm.date or hm.date >= today:
            continue
        if key in bi and bi[key][2].date and bi[key][2].date < today:
            continue    # published before: compared above
        if key not in bi or (bi[key][2].date, bi[key][2].freeze) != (hm.date, hm.freeze):
            problems.append(Problem("history", hp.file, hm.line,
                                    f"{hp.title(hv, hm)} is dated {hm.date}, which is in the past (today is {today}).",
                                    "New or moved milestones must be dated today or later. "
                                    "If it is a past release missing from the record, add it in a separate, explained pull request."))
    return problems


def validate(schedule: Schedule, load_problems: list[Problem] | None = None, *,
             base: Schedule | None = None, today: dt.date | None = None) -> list[Problem]:
    c = _Checker(schedule)
    c.problems += load_problems or []
    c.products()
    for p in schedule.products:
        c.product(p)
    if base is not None and today is not None:
        c.problems += check_history(schedule, base, today)
    return sorted(c.problems, key=lambda x: (x.file, x.line or 0, x.severity != "error"))


def errors(problems: list[Problem]) -> list[Problem]:
    return [p for p in problems if p.severity == "error"]
