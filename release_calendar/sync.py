"""One-way sync: make the calendar match the schedule exactly.

    python -m release_calendar.sync [--apply] [--calendar ID] [--key FILE] [--adopt sample/adoption.yaml]
                                    [--backup FILE.ics]

Each milestone is one all-day event, found by its key (alpha/2027.1/eap1) in the event's
private extended properties. The plan creates missing events, updates events that differ
and deletes everything else, including events added by hand. Without --apply it only
prints the plan. With --apply it applies the plan, re-reads the calendar and checks that
nothing is left to do, so a second run changes nothing. With --backup, a run that is about
to change the calendar first saves its events to an .ics file that Google Calendar can import.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO
from urllib.parse import quote
from zoneinfo import ZoneInfo

import icalendar
import yaml

from .model import Schedule, load_schedule
from .validate import errors, validate

KEY = "release-sync-key"
MANAGED_BY = "managed-by"
MARKER = "release-sync"
REPOSITORY = "repository"     # private extended properties, set when the schedule has them
BRANCH = "branch"

EXIT_TOO_MANY_DELETES = 3
EXIT_NOT_CONVERGED = 4


def build_source(repository: str | None, branch: str | None) -> str:
    """Where the build is cut from: 'Branch: release/2027.1 (https://github.com/example/alpha-ide/tree/release/2027.1)'."""
    repo_url = f"https://github.com/{repository}" if repository else ""
    if branch:
        return f"Branch: {branch}" + (f" ({repo_url}/tree/{quote(branch, safe='/')})" if repo_url else "")
    return f"Repository: {repo_url}" if repo_url else ""


def description(freeze: dt.date, note: str, source: str, build: str = "") -> str:
    parts = [f"Build freeze: {freeze.isoformat()} ({freeze.strftime('%a')})" + (f"\n{build}" if build else "")]
    if note:
        parts.append(note)
    parts.append(f"Managed in Git: {source}. Change the schedule there by pull request; "
                 "edits made in the calendar are overwritten.")
    return "\n\n".join(parts)


def desired_events(schedule: Schedule, source_url: str) -> dict[str, dict]:
    """Milestone key -> event body. The schedule must already have passed validation."""
    out = {}
    for p, v, m in schedule.milestones():
        key = p.key(v, m)
        private = {KEY: key, MANAGED_BY: MARKER}
        private.update({k: x for k, x in ((REPOSITORY, p.repository), (BRANCH, v.branch)) if x})
        out[key] = {
            "summary": p.title(v, m),
            "description": description(m.freeze, m.note, f"{source_url.rstrip('/')}/{p.id}.yaml",
                                       build_source(p.repository, v.branch)),
            "start": {"date": m.date.isoformat()},
            "end": {"date": (m.date + dt.timedelta(days=1)).isoformat()},
            "transparency": "transparent",
            "extendedProperties": {"private": private},
        }
    return out


def _when(t: dict | None) -> tuple[str, str]:
    t = t or {}
    if "date" in t:
        return ("date", t["date"])
    return ("dateTime", t.get("dateTime", ""))


def _private(ev: dict) -> dict:
    return dict((ev.get("extendedProperties") or {}).get("private") or {})


def normalize(ev: dict) -> dict:
    """The fields the sync owns, with Google's defaults filled in: it omits empty fields and opaque transparency."""
    return {
        "summary": ev.get("summary", ""),
        "description": ev.get("description", ""),
        "start": _when(ev.get("start")),
        "end": _when(ev.get("end")),
        "transparency": ev.get("transparency", "opaque"),
        "location": ev.get("location", ""),
        "recurrence": list(ev.get("recurrence") or []),
        "private": _private(ev),
    }


def event_day(ev: dict) -> str:
    return _when(ev.get("start"))[1][:10]


def _show_when(w: tuple[str, str]) -> str:
    kind, value = w
    return f"all-day {value}" if kind == "date" else f"{value[:10]} {value[11:16]}"


def differences(actual: dict, desired: dict) -> list[str]:
    a, d = normalize(actual), normalize(desired)
    out = []
    if a["summary"] != d["summary"]:
        out.append(f'title "{a["summary"]}" -> "{d["summary"]}"')
    if a["start"] != d["start"]:
        if a["start"][0] == d["start"][0]:
            out.append(f"date {a['start'][1]} -> {d['start'][1]}")
        else:
            out.append(f"{_show_when(a['start'])} -> {_show_when(d['start'])}")
    elif a["end"] != d["end"]:
        out.append(f"end {_show_when(a['end'])} -> {_show_when(d['end'])}")
    if a["description"] != d["description"]:
        out.append("description")
    if a["transparency"] != d["transparency"]:
        out.append(f"shown as {'busy' if a['transparency'] == 'opaque' else 'free'} -> "
                   f"{'busy' if d['transparency'] == 'opaque' else 'free'}")
    if a["location"] != d["location"]:
        out.append(f'location "{a["location"]}" cleared')
    if a["recurrence"] != d["recurrence"]:
        out.append("recurrence removed")
    if a["private"] != d["private"]:
        if KEY not in a["private"]:
            out.append("key added")
        else:
            out.append("hidden properties")
    return out


@dataclass
class Change:
    action: str                 # "create", "update" or "delete"
    day: str                    # YYYY-MM-DD, for display and ordering
    title: str
    key: str = ""               # milestone key (create/update) or the stale key (delete)
    event_id: str = ""
    body: dict | None = None    # create/update
    reason: str = ""            # delete
    details: list[str] = field(default_factory=list)   # update

    def line(self, width: int) -> str:
        if self.action == "create":
            return f"+ create  {self.key:<{width}}  {self.day}  \"{self.title}\""
        if self.action == "update":
            return f"~ update  {self.key:<{width}}  {self.day}  {'; '.join(self.details)}"
        return f"- delete  {self.reason:<{width}}  {self.day}  \"{self.title}\""


@dataclass
class Plan:
    changes: list[Change]
    unchanged: int

    def count(self, action: str) -> int:
        return sum(1 for c in self.changes if c.action == action)

    @property
    def empty(self) -> bool:
        return not self.changes


def make_plan(desired: dict[str, dict], events: list[dict], adopt: dict[str, str] | None = None) -> Plan:
    adopt = adopt or {}
    events = [e for e in events if e.get("status") != "cancelled"]
    ids = {e["id"] for e in events}
    # A modified occurrence of a recurring series goes with its series: deleting the master deletes it.
    events = [e for e in events if e.get("recurringEventId") not in ids]
    events.sort(key=lambda e: (e.get("created", ""), e["id"]))

    managed: dict[str, list[dict]] = {}
    unmanaged_by_uid: dict[str, dict] = {}
    for e in events:
        k = _private(e).get(KEY)
        if k:
            managed.setdefault(k, []).append(e)
        elif e.get("iCalUID"):
            unmanaged_by_uid.setdefault(e["iCalUID"], e)

    used: set[str] = set()
    creates, updates, deletes = [], [], []
    unchanged = 0
    for key, body in desired.items():
        found = managed.get(key, [])
        ev, adopted = (found[0], False) if found else (None, False)
        for dup in found[1:]:
            used.add(dup["id"])
            deletes.append(Change("delete", event_day(dup), dup.get("summary", ""), key=key, event_id=dup["id"],
                                  reason=f"duplicate of {key}"))
        if ev is None and key in adopt:
            cand = unmanaged_by_uid.get(adopt[key])
            if cand and cand["id"] not in used:
                ev, adopted = cand, True
        if ev is None:
            creates.append(Change("create", body["start"]["date"], body["summary"], key=key, body=body))
            continue
        used.add(ev["id"])
        diff = differences(ev, body)
        if adopted:
            diff = [d for d in diff if d != "key added"]
            diff.insert(0, f'adopted "{ev.get("summary", "")}"')
        if diff:
            updates.append(Change("update", body["start"]["date"], body["summary"], key=key, event_id=ev["id"],
                                  body=body, details=diff))
        else:
            unchanged += 1

    for e in events:
        if e["id"] in used:
            continue
        k = _private(e).get(KEY)
        if k:
            reason = f"{k} no longer in schedule"
        elif e.get("recurrence"):
            reason = "recurring, not in schedule"
        elif e.get("recurringEventId"):
            reason = "occurrence, not in schedule"
        else:
            reason = "not in schedule"
        deletes.append(Change("delete", event_day(e), e.get("summary", "(no title)"), key=k or "",
                              event_id=e["id"], reason=reason))

    order = lambda c: (c.day, c.key, c.title, c.event_id)
    return Plan(sorted(creates, key=order) + sorted(updates, key=order) + sorted(deletes, key=order), unchanged)


def load_adoption(path: Path) -> dict[str, str]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        raise SystemExit(f"{path}: expected lines of the form 'product/version/milestone: event-uid'.")
    return data


def _ics_time(t: dict):
    """A Google start/end as an iCalendar value: a date, or a date-time in the event's own time zone."""
    if "date" in t:
        return dt.date.fromisoformat(t["date"])
    value = dt.datetime.fromisoformat(t["dateTime"])
    # A named zone, not just an offset, keeps a recurring series right across daylight saving time.
    return value.astimezone(ZoneInfo(t["timeZone"])) if t.get("timeZone") else value


def backup_ics(events: list[dict]) -> bytes:
    """The events as an .ics file for Google Calendar's import. Hidden (extended) properties are not kept:
    re-imported events are unmanaged, so a later sync with --adopt can take them over again."""
    cal = icalendar.Calendar()
    cal.add("prodid", "-//release-sync//backup//EN")
    cal.add("version", "2.0")
    for e in events:
        ev = icalendar.Event()
        ev.add("uid", e.get("iCalUID") or e["id"])
        ev.add("summary", e.get("summary", ""))
        ev.add("dtstart", _ics_time(e.get("start") or {}))
        ev.add("dtend", _ics_time(e.get("end") or e.get("start") or {}))
        if e.get("originalStartTime"):   # a moved occurrence of a series: same UID, which occurrence it replaces
            ev.add("recurrence-id", _ics_time(e["originalStartTime"]))
        for field_name in ("description", "location"):
            if e.get(field_name):
                ev.add(field_name, e[field_name])
        ev.add("transp", "TRANSPARENT" if e.get("transparency") == "transparent" else "OPAQUE")
        for line in e.get("recurrence") or []:   # "RRULE:...", "EXDATE;TZID=...:..." as Google stores them
            for name, value in icalendar.Event.from_ical(f"BEGIN:VEVENT\r\n{line}\r\nEND:VEVENT\r\n").items():
                ev.add(name, value, encode=False)
        cal.add_component(ev)
    cal.add_missing_timezones()
    return cal.to_ical()


def print_plan(plan: Plan, out: TextIO) -> None:
    width = max([len(c.key) for c in plan.changes if c.action != "delete"] +
                [len(c.reason) for c in plan.changes if c.action == "delete"] + [0])
    for c in plan.changes:
        print(c.line(width), file=out)
    print(f"{plan.count('create')} create, {plan.count('update')} update, {plan.count('delete')} delete, "
          f"{plan.unchanged} unchanged", file=out)


def apply_plan(plan: Plan, cal) -> None:
    for c in plan.changes:
        if c.action == "create":
            cal.insert(c.body)
        elif c.action == "update":
            cal.update(c.event_id, c.body)
        else:
            cal.delete(c.event_id)


def run(schedule: Schedule, cal, *, apply: bool = False, max_deletes: int = 5,
        adopt: dict[str, str] | None = None, source_url: str = "schedule", backup: Path | None = None,
        out: TextIO) -> int:
    desired = desired_events(schedule, source_url)
    events = cal.list_events()
    plan = make_plan(desired, events, adopt)
    print(f"Calendar {cal.label}: {len(events)} event(s). Schedule: {len(desired)} milestone(s).", file=out)
    print_plan(plan, out)

    deletes = plan.count("delete")
    if deletes > max_deletes:
        print(f"\nRefusing to {'apply' if apply else 'continue'}: {deletes} events would be deleted, more than the "
              f"limit of {max_deletes}. Nothing was changed. Review every deletion above; if they are all intended, "
              f"re-run with --max-deletes {deletes}.", file=out)
        return EXIT_TOO_MANY_DELETES
    if plan.empty:
        print("The calendar already matches the schedule.", file=out)
        return 0
    if not apply:
        print("Dry run: nothing was changed. Re-run with --apply to make these changes.", file=out)
        return 0

    if backup:
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(backup_ics(events))
        print(f"Saved the {len(events)} event(s) as they were to {backup} (Google Calendar: "
              "Settings → Import & export → Import).", file=out)
    apply_plan(plan, cal)
    print(f"Applied {len(plan.changes)} change(s).", file=out)
    after = make_plan(desired, cal.list_events(), adopt)
    if not after.empty:
        print("\nThe calendar still differs from the schedule after applying:", file=out)
        print_plan(after, out)
        return EXIT_NOT_CONVERGED
    print("Verified: the calendar now matches the schedule.", file=out)
    return 0


def github_repo(url: str) -> str | None:
    """owner/name from https://github.com/owner/name(.git) or git@github.com:owner/name(.git), else None."""
    m = re.search(r"github\.com[:/]+([^/]+/[^/]+?)(?:\.git)?/?$", url)
    return m[1] if m else None


def default_source_url() -> str:
    """$RELEASE_SYNC_SOURCE_URL, else the schedule folder on GitHub according to the git remote, else "schedule"."""
    if os.environ.get("RELEASE_SYNC_SOURCE_URL"):
        return os.environ["RELEASE_SYNC_SOURCE_URL"]
    try:
        remote = subprocess.run(["git", "remote", "get-url", "origin"], capture_output=True, text=True).stdout.strip()
    except OSError:
        remote = ""
    repo = github_repo(remote)
    return f"https://github.com/{repo}/blob/main/schedule" if repo else "schedule"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m release_calendar.sync", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--schedule", default="schedule")
    ap.add_argument("--calendar", help="Google Calendar ID (default: $RELEASE_SYNC_CALENDAR_ID)")
    ap.add_argument("--key", help="service-account key file (default: $RELEASE_SYNC_KEY_FILE or $RELEASE_SYNC_KEY_JSON)")
    ap.add_argument("--apply", action="store_true", help="make the changes; without it nothing is changed")
    ap.add_argument("--max-deletes", type=int, default=5, help="refuse to run if more events would be deleted")
    ap.add_argument("--adopt", help="adoption map from the conversion, for the first sync")
    ap.add_argument("--backup", help="before applying any change, save the calendar's events to this .ics file")
    ap.add_argument("--source-url", help="where the schedule lives, linked from every event "
                    "(default: $RELEASE_SYNC_SOURCE_URL, or the schedule folder on GitHub from the git remote)")
    a = ap.parse_args(argv)

    schedule, problems = load_schedule(Path(a.schedule), Path.cwd())
    errs = errors(validate(schedule, problems))
    if errs:
        for p in errs:
            print(p.format())
        print(f"\nRefusing to sync: the schedule has {len(errs)} error(s). "
              "Run python -m release_calendar.validate and fix them first.")
        return 2
    calendar_id = a.calendar or os.environ.get("RELEASE_SYNC_CALENDAR_ID")
    if not calendar_id:
        print("No calendar given: pass --calendar or set RELEASE_SYNC_CALENDAR_ID.")
        return 2

    from .gcal import GoogleCalendar
    cal = GoogleCalendar.connect(calendar_id, a.key)
    adopt = load_adoption(Path(a.adopt)) if a.adopt else {}
    return run(schedule, cal, apply=a.apply, max_deletes=a.max_deletes, adopt=adopt,
               source_url=a.source_url or default_source_url(), backup=Path(a.backup) if a.backup else None,
               out=sys.stdout)


if __name__ == "__main__":
    sys.exit(main())
