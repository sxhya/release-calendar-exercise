"""One-way sync: make the calendar match the schedule exactly.

1. Desired state: one all-day event per milestone, identified by a key such as
   alpha/2027.1/eap1 stored in the event's private extended properties.
2. Actual state: every event in the calendar (recurring series as one item).
3. Plan: create keys without an event; update events whose fields differ; delete
   everything else (events without a key, including manual ones; keys no longer in
   the schedule; duplicate events of one key).
4. Apply only with --apply, then re-read the calendar and check the plan is empty.

The plan is computed from the full current state every time, so running it twice
is safe: the second run finds nothing to do.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

import yaml

from .gcal import Calendar
from .model import Schedule

KEY = "release-sync-key"
MANAGED_BY = "managed-by"
MARKER = "release-sync"

EXIT_TOO_MANY_DELETES = 3
EXIT_NOT_CONVERGED = 4


# ---------------------------------------------------------------- desired state


def description(freeze: dt.date, note: str, source: str) -> str:
    parts = [f"Build freeze: {freeze.isoformat()} ({freeze.strftime('%a')})"]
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
        out[key] = {
            "summary": p.title(v, m),
            "description": description(m.freeze, m.note, f"{source_url.rstrip('/')}/{p.id}.yaml"),
            "start": {"date": m.date.isoformat()},
            "end": {"date": (m.date + dt.timedelta(days=1)).isoformat()},
            "transparency": "transparent",
            "extendedProperties": {"private": {KEY: key, MANAGED_BY: MARKER}},
        }
    return out


# ---------------------------------------------------------------- comparing events


def _when(t: dict | None) -> tuple[str, str]:
    t = t or {}
    if "date" in t:
        return ("date", t["date"])
    return ("dateTime", t.get("dateTime", ""))


def _private(ev: dict) -> dict:
    return dict((ev.get("extendedProperties") or {}).get("private") or {})


def normalize(ev: dict) -> dict:
    """The fields the sync owns, with Google's defaults filled in (it omits opaque transparency, empty fields)."""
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
    kind, value = _when(ev.get("start"))
    return value[:10]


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


# ---------------------------------------------------------------- plan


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


# ---------------------------------------------------------------- running


def load_adoption(path: Path) -> dict[str, str]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        raise SystemExit(f"{path}: expected lines of the form 'product/version/milestone: event-uid'.")
    return data


def print_plan(plan: Plan, out: TextIO) -> None:
    width = max([len(c.key) for c in plan.changes if c.action != "delete"] +
                [len(c.reason) for c in plan.changes if c.action == "delete"] + [0])
    for c in plan.changes:
        print(c.line(width), file=out)
    print(f"{plan.count('create')} create, {plan.count('update')} update, {plan.count('delete')} delete, "
          f"{plan.unchanged} unchanged", file=out)


def apply_plan(plan: Plan, cal: Calendar) -> None:
    for c in plan.changes:
        if c.action == "create":
            cal.insert(c.body)
        elif c.action == "update":
            cal.update(c.event_id, c.body)
        else:
            cal.delete(c.event_id)


def run(schedule: Schedule, cal: Calendar, *, apply: bool = False, max_deletes: int = 5,
        adopt: dict[str, str] | None = None, source_url: str = "schedule", out: TextIO) -> int:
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

    apply_plan(plan, cal)
    print(f"Applied {len(plan.changes)} change(s).", file=out)
    after = make_plan(desired, cal.list_events(), adopt)
    if not after.empty:
        print("\nThe calendar still differs from the schedule after applying:", file=out)
        print_plan(after, out)
        return EXIT_NOT_CONVERGED
    print("Verified: the calendar now matches the schedule.", file=out)
    return 0
