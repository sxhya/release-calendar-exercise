"""Command line: python -m release_calendar {convert,validate,sync} ...

  convert   .ics export -> schedule/*.yaml (+ report, + adoption map)
  validate  check the schedule's business rules; exit 1 on any error
  sync      make the Google Calendar match the schedule (dry run unless --apply)
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from zoneinfo import ZoneInfo

from . import model, validate as v

TZ = "Europe/Berlin"
ROOT = Path.cwd()


def today(tz: str = TZ) -> dt.date:
    try:
        return dt.datetime.now(ZoneInfo(tz)).date()
    except Exception:   # no tz database on the machine
        return dt.datetime.now(dt.timezone.utc).date()


def git_schedule(ref: str, path: str) -> Path | None:
    """Extract <path>/*.yaml at a git ref into a temp dir. None if the ref has no such directory."""
    try:
        names = subprocess.run(["git", "ls-tree", "--name-only", f"{ref}:{path}"],
                               check=True, capture_output=True, text=True).stdout.split()
    except subprocess.CalledProcessError as e:
        if "Not a valid object name" in e.stderr or "not a tree object" in e.stderr:
            return None
        raise SystemExit(f"can't read {path}/ at {ref}: {e.stderr.strip()}")
    out = Path(tempfile.mkdtemp(prefix="schedule-base-"))
    for n in names:
        if n.endswith((".yaml", ".yml")):
            blob = subprocess.run(["git", "show", f"{ref}:{path}/{n}"], check=True, capture_output=True).stdout
            (out / n).write_bytes(blob)
    return out


# ---------------------------------------------------------------- TeamCity output


def tc_escape(s: str) -> str:
    for a, b in (("|", "||"), ("'", "|'"), ("\n", "|n"), ("\r", "|r"), ("[", "|["), ("]", "|]")):
        s = s.replace(a, b)
    return s


def report_teamcity(problems: list[model.Problem]) -> None:
    """One TeamCity test per rule: failed if it has errors, passed otherwise (warnings go to stdout)."""
    by_rule: dict[str, list[model.Problem]] = {r: [] for r in v.RULES}
    for p in problems:
        by_rule.setdefault(p.rule, []).append(p)
    print("##teamcity[testSuiteStarted name='schedule']")
    for rule, probs in by_rule.items():
        name = tc_escape(f"schedule.{rule}: {v.RULES.get(rule, rule)}")
        print(f"##teamcity[testStarted name='{name}']")
        errs = [p for p in probs if p.severity == "error"]
        warns = [p for p in probs if p.severity != "error"]
        if warns:
            print(f"##teamcity[testStdOut name='{name}' out='{tc_escape(chr(10).join(p.format() for p in warns))}']")
        if errs:
            print(f"##teamcity[testFailed name='{name}' message='{tc_escape(f'{len(errs)} error(s)')}' "
                  f"details='{tc_escape(chr(10).join(p.format() for p in errs))}']")
        print(f"##teamcity[testFinished name='{name}']")
    print("##teamcity[testSuiteFinished name='schedule']")


# ---------------------------------------------------------------- commands


def load_and_validate(schedule_dir: Path, base_ref: str | None = None, on: dt.date | None = None,
                      quiet_base: bool = False):
    schedule, problems = model.load_schedule(schedule_dir, ROOT)
    base = None
    if base_ref:
        base_dir = git_schedule(base_ref, os.path.relpath(schedule_dir.resolve(), ROOT.resolve()))
        if base_dir is None:
            if not quiet_base:
                print(f"note: {base_ref} has no {schedule_dir}/ yet, so the history check is skipped.")
        else:
            base, base_problems = model.load_schedule(base_dir)
            if v.errors(base_problems) and not quiet_base:
                print(f"note: the schedule on {base_ref} doesn't load cleanly; the history check uses what could be read.")
    return schedule, v.validate(schedule, problems, base=base, today=on or today())


def cmd_validate(a) -> int:
    schedule, problems = load_and_validate(Path(a.schedule), a.base_ref, a.today)
    errs = v.errors(problems)
    if a.teamcity:
        report_teamcity(problems)
    for p in problems:
        print(p.format())
        print()
    n_ms = sum(1 for _ in schedule.milestones())
    summary = (f"{len(schedule.products)} product(s), {n_ms} milestone(s): "
               f"{len(errs)} error(s), {len(problems) - len(errs)} warning(s).")
    print(summary if problems else f"OK: {summary}")
    return 1 if errs else 0


def cmd_convert(a) -> int:
    from . import convert
    report = convert.run(Path(a.ics), Path(a.fixes) if a.fixes else None, Path(a.out),
                         Path(a.adoption) if a.adoption else None, apply_fixes=not a.no_fixes)
    print(report)
    if a.report:
        Path(a.report).write_text(report, encoding="utf-8")
    return 0


def cmd_sync(a) -> int:
    from . import gcal, sync
    schedule, problems = load_and_validate(Path(a.schedule), None, None)
    errs = v.errors(problems)
    if errs:
        for p in errs:
            print(p.format())
        print(f"\nRefusing to sync: the schedule has {len(errs)} error(s). Run `validate` and fix them first.")
        return 2
    calendar_id = a.calendar or os.environ.get("RELEASE_SYNC_CALENDAR_ID")
    if not calendar_id:
        print("No calendar given: pass --calendar or set RELEASE_SYNC_CALENDAR_ID.")
        return 2
    cal = gcal.GoogleCalendar.connect(calendar_id, a.key)
    adopt = sync.load_adoption(Path(a.adopt)) if a.adopt else {}
    return sync.run(schedule, cal, apply=a.apply, max_deletes=a.max_deletes, adopt=adopt,
                    source_url=a.source_url, out=sys.stdout)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m release_calendar", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("validate", help="check the schedule's business rules")
    p.add_argument("--schedule", default="schedule", help="directory with <product>.yaml files (default: schedule)")
    p.add_argument("--base-ref", help="git ref to compare with for the history check, e.g. origin/main")
    p.add_argument("--today", type=dt.date.fromisoformat, help="pretend today is this date (YYYY-MM-DD)")
    p.add_argument("--teamcity", action="store_true", default=bool(os.environ.get("TEAMCITY_VERSION")),
                   help="also report each rule as a TeamCity test (default when run inside TeamCity)")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("convert", help="convert a calendar export (.ics) into schedule files")
    p.add_argument("ics")
    p.add_argument("--fixes", help="YAML with products, aliases and reviewed fixes")
    p.add_argument("--no-fixes", action="store_true", help="ignore the fixes in --fixes (to see the raw problems)")
    p.add_argument("--out", default="schedule", help="output directory (default: schedule)")
    p.add_argument("--adoption", help="write the adoption map (milestone key -> event UID) here")
    p.add_argument("--report", help="also write the report to this file")
    p.set_defaults(func=cmd_convert)

    p = sub.add_parser("sync", help="make the calendar match the schedule (dry run unless --apply)")
    p.add_argument("--schedule", default="schedule")
    p.add_argument("--calendar", help="Google Calendar ID (or env RELEASE_SYNC_CALENDAR_ID)")
    p.add_argument("--key", help="service-account key file (or env RELEASE_SYNC_KEY_FILE / RELEASE_SYNC_KEY_JSON)")
    p.add_argument("--apply", action="store_true", help="write the changes; without it nothing is changed")
    p.add_argument("--max-deletes", type=int, default=5,
                   help="refuse to run if more events than this would be deleted (default: 5)")
    p.add_argument("--adopt", help="adoption map from `convert` for the first sync at cutover")
    p.add_argument("--source-url", default="https://github.com/sxhya/release-calendar-exercise/blob/main/schedule",
                   help="where the schedule lives; shown in every event's description")
    p.set_defaults(func=cmd_sync)

    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
