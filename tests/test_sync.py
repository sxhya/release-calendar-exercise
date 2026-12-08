"""The sync against an in-memory calendar, seeded from the messy sample export."""
import copy
import datetime as dt
import io
import itertools
import subprocess
from zoneinfo import ZoneInfo

import icalendar
import pytest
from conftest import CONVERTED, ROOT

from release_calendar import convert, model, sync

ICS = ROOT / "sample" / "calendar-export.ics"
ADOPTION = ROOT / "sample" / "adoption.yaml"


class FakeCalendar:
    """GoogleCalendar's interface over a dict. update() replaces the whole event, like the API."""

    def __init__(self):
        self.label = "'fake'"
        self.events: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []
        self._ids = itertools.count(1)

    def add(self, body: dict) -> dict:
        """An event created by hand."""
        n = next(self._ids)
        ev = copy.deepcopy(body)
        ev["id"] = f"ev{n:04d}"
        ev.setdefault("iCalUID", f"{ev['id']}@fake")
        ev["created"] = f"2026-01-01T00:{n // 60:02d}:{n % 60:02d}Z"
        self.events[ev["id"]] = ev
        return copy.deepcopy(ev)

    def list_events(self) -> list[dict]:
        return [copy.deepcopy(e) for e in self.events.values()]

    def insert(self, body: dict) -> dict:
        ev = self.add(body)
        self.calls.append(("insert", ev["id"]))
        return ev

    def update(self, event_id: str, body: dict) -> dict:
        old = self.events[event_id]
        self.events[event_id] = {**copy.deepcopy(body), **{k: old[k] for k in ("id", "iCalUID", "created")}}
        self.calls.append(("update", event_id))
        return copy.deepcopy(self.events[event_id])

    def delete(self, event_id: str) -> None:
        self.events.pop(event_id, None)
        for eid in [i for i, e in self.events.items() if e.get("recurringEventId") == event_id]:
            del self.events[eid]   # a series takes its modified occurrences with it
        self.calls.append(("delete", event_id))


def _when(prop) -> dict:
    v = prop.dt
    if isinstance(v, dt.datetime):
        return {"dateTime": v.isoformat(), "timeZone": prop.params.get("TZID", "UTC")}
    return {"date": v.isoformat()}


def seeded() -> FakeCalendar:
    """The test calendar as dev/seed_test_calendar.py fills it."""
    cal = FakeCalendar()
    for ev in icalendar.Calendar.from_ical(ICS.read_bytes()).walk("VEVENT"):
        body = {"iCalUID": str(ev["UID"]), "summary": str(ev["SUMMARY"]),
                "start": _when(ev["DTSTART"]), "end": _when(ev["DTEND"])}
        if str(ev.get("TRANSP", "")) == "TRANSPARENT":
            body["transparency"] = "transparent"
        for ics, api in (("DESCRIPTION", "description"), ("LOCATION", "location")):
            if str(ev.get(ics, "")):
                body[api] = str(ev[ics])
        if "RRULE" in ev:
            body["recurrence"] = ["RRULE:" + ev["RRULE"].to_ical().decode()]
        cal.add(body)
    return cal


@pytest.fixture
def schedule() -> model.Schedule:
    s, problems = model.load_schedule(CONVERTED)
    assert not [p for p in problems if p.severity == "error"], problems
    return s


@pytest.fixture
def adopt() -> dict[str, str]:
    return sync.load_adoption(ADOPTION)


def plan_for(schedule, cal, adopt=None) -> sync.Plan:
    return sync.make_plan(sync.desired_events(schedule, "https://example/schedule"), cal.list_events(), adopt)


def run(schedule, cal, **kw) -> tuple[int, str]:
    out = io.StringIO()
    kw.setdefault("source_url", "https://example/schedule")
    code = sync.run(schedule, cal, out=out, **kw)
    return code, out.getvalue()


def synced(schedule, adopt) -> FakeCalendar:
    cal = seeded()
    code, text = run(schedule, cal, apply=True, adopt=adopt)
    assert code == 0, text
    cal.calls.clear()
    return cal


def find(cal: FakeCalendar, key: str) -> dict:
    return next(e for e in cal.events.values() if sync._private(e).get(sync.KEY) == key)


def test_first_sync_with_adoption_updates_in_place(schedule, adopt):
    p = plan_for(schedule, seeded(), adopt)
    assert (p.count("create"), p.count("update"), p.count("delete")) == (0, 20, 4)
    deleted = sorted(c.title for c in p.changes if c.action == "delete")
    assert deleted == ["Alpha IDE 2026.3 retro", "Office closed", "Release sync", "SKIPPED: Alpha IDE 2027.1 EAP 3"]
    upd = {c.key: c for c in p.changes if c.action == "update"}
    assert 'title "Alpha IDE 2026.3 Release" -> "Beta Studio 2026.3 Release"' in upd["beta/2026.3/release"].details
    assert 'title "Alpha IDE 2027.1 EAP 4" -> "Alpha IDE 2027.1 EAP 3"' in upd["alpha/2027.1/eap3"].details
    assert any("all-day 2027-01-21" in d for d in upd["beta/2027.1/eap1"].details)   # timed -> all-day
    assert 'title "Alpha IDE 2027.1 RC #2" -> "Alpha IDE 2027.1 RC 2"' in upd["alpha/2027.1/rc2"].details
    assert 'title "Alpha 2026.3.1 RC1" -> "Alpha IDE 2026.3.1 RC 1"' in upd["alpha/2026.3.1/rc1"].details
    assert all(c.details[0].startswith("adopted ") for c in upd.values())


def test_first_sync_without_adoption_is_blocked_by_delete_limit(schedule):
    cal = seeded()
    before = copy.deepcopy(cal.events)
    p = plan_for(schedule, cal)
    assert (p.count("create"), p.count("update"), p.count("delete")) == (20, 0, 24)
    code, text = run(schedule, cal, apply=True, max_deletes=5)
    assert code == sync.EXIT_TOO_MANY_DELETES
    assert "re-run with --max-deletes 24" in text
    assert cal.events == before and cal.calls == []


def test_dry_run_changes_nothing(schedule, adopt):
    cal = seeded()
    before = copy.deepcopy(cal.events)
    code, text = run(schedule, cal, adopt=adopt)
    assert code == 0
    assert "0 create, 20 update, 4 delete, 0 unchanged" in text
    assert "Dry run: nothing was changed" in text
    assert cal.events == before and cal.calls == []


def test_events_name_their_branch_and_repository(schedule):
    desired = sync.desired_events(schedule, "https://example/schedule")
    rc = desired["alpha/2027.1.1/rc1"]
    assert rc["description"].startswith(
        "Build freeze: 2027-04-09 (Fri)\n"
        "Branch: release/2027.1 (https://github.com/example/alpha-ide/tree/release/2027.1)\n\n")
    assert rc["extendedProperties"]["private"] == {sync.KEY: "alpha/2027.1.1/rc1", sync.MANAGED_BY: sync.MARKER,
                                                   sync.REPOSITORY: "example/alpha-ide",
                                                   sync.BRANCH: "release/2027.1"}
    assert "Branch: 271 (https://github.com/example/beta-studio/tree/271)" in desired["beta/2027.1/eap1"]["description"]


@pytest.mark.parametrize("repository, branch, expected", [
    ("example/alpha-ide", "release/2027.1", "Branch: release/2027.1 (https://github.com/example/alpha-ide/tree/release/2027.1)"),
    ("example/alpha-ide", "fix #1", "Branch: fix #1 (https://github.com/example/alpha-ide/tree/fix%20%231)"),
    (None, "271", "Branch: 271"),
    ("example/alpha-ide", None, "Repository: https://github.com/example/alpha-ide"),
    (None, None, ""),
])
def test_build_source(repository, branch, expected):
    assert sync.build_source(repository, branch) == expected


def test_events_without_branch_or_repository(tmp_path):
    (tmp_path / "alpha.yaml").write_text(
        'product: alpha\nname: Alpha IDE\nversions:\n  - version: "2027.1"\n'
        "    release: {freeze: 2027-03-23, date: 2027-03-30}\n")
    [body] = sync.desired_events(model.load_schedule(tmp_path)[0], "https://example/schedule").values()
    assert body["description"].startswith("Build freeze: 2027-03-23 (Tue)\n\nManaged in Git")
    assert set(body["extendedProperties"]["private"]) == {sync.KEY, sync.MANAGED_BY}


def test_a_new_branch_updates_the_events(schedule, adopt):
    cal = synced(schedule, adopt)
    for v in schedule.products[0].versions:
        if v.version == "2027.1.1":
            v.branch = "release/2027.1.x"
    p = plan_for(schedule, cal, adopt)
    assert sorted(c.key for c in p.changes) == ["alpha/2027.1.1/rc1", "alpha/2027.1.1/release"]
    assert all(c.details == ["description", "hidden properties"] for c in p.changes)


def test_apply_is_idempotent_and_keeps_event_ids(schedule, adopt):
    cal = seeded()
    adopted_ids = {e["id"] for e in cal.events.values() if e["iCalUID"] in adopt.values()}
    code, text = run(schedule, cal, apply=True, adopt=adopt)
    assert code == 0 and "Verified: the calendar now matches the schedule." in text
    assert set(cal.events) == adopted_ids            # same events, updated in place
    assert plan_for(schedule, cal, adopt).empty
    calls = len(cal.calls)
    code, text = run(schedule, cal, apply=True, adopt=adopt)
    assert code == 0 and "already matches" in text and len(cal.calls) == calls
    e = find(cal, "alpha/2027.1/eap1")
    assert e["start"] == {"date": "2027-01-19"} and e["end"] == {"date": "2027-01-20"}
    assert e["description"].startswith("Build freeze: 2027-01-15 (Fri)")
    assert "https://example/schedule/alpha.yaml" in e["description"]


def test_fresh_calendar_gets_all_events(schedule):
    cal = FakeCalendar()
    code, text = run(schedule, cal, apply=True)
    assert code == 0 and len(cal.events) == 20
    assert plan_for(schedule, cal).empty


def test_manual_event_is_deleted(schedule, adopt):
    cal = synced(schedule, adopt)
    cal.add({"summary": "Team offsite", "start": {"date": "2027-02-10"}, "end": {"date": "2027-02-11"}})
    p = plan_for(schedule, cal)
    assert [(c.action, c.title, c.reason) for c in p.changes] == [("delete", "Team offsite", "not in schedule")]


def test_hand_edit_of_managed_event_is_reverted(schedule, adopt):
    cal = synced(schedule, adopt)
    e = find(cal, "beta/2027.1/release")
    e.update(summary="Beta Studio 2027.1 Release (maybe later?)", location="Room Orion")
    e["start"] = {"date": "2027-04-15"}
    e["end"] = {"date": "2027-04-16"}
    p = plan_for(schedule, cal)
    assert len(p.changes) == 1 and p.changes[0].action == "update"
    assert p.changes[0].details == ['title "Beta Studio 2027.1 Release (maybe later?)" -> "Beta Studio 2027.1 Release"',
                                    "date 2027-04-15 -> 2027-04-08", 'location "Room Orion" cleared']
    sync.apply_plan(p, cal)
    assert plan_for(schedule, cal).empty
    assert "location" not in find(cal, "beta/2027.1/release")


def _milestone(schedule, key):
    return next(m for p, v, m in schedule.milestones() if p.key(v, m) == key)


def test_date_change_in_config_is_one_update(schedule, adopt):
    cal = synced(schedule, adopt)
    m = _milestone(schedule, "alpha/2027.1/release")
    m.date, m.freeze = dt.date(2027, 4, 6), dt.date(2027, 3, 30)
    p = plan_for(schedule, cal)
    assert [(c.action, c.key) for c in p.changes] == [("update", "alpha/2027.1/release")]
    assert p.changes[0].details == ["date 2027-03-30 -> 2027-04-06", "description"]


def test_removing_milestone_is_one_delete(schedule, adopt):
    cal = synced(schedule, adopt)
    beta = next(p for p in schedule.products if p.id == "beta")
    v = next(v for v in beta.versions if v.version == "2027.1")
    v.eaps.pop()   # skip the last EAP: delete it
    p = plan_for(schedule, cal)
    assert [(c.action, c.reason) for c in p.changes] == [("delete", "beta/2027.1/eap4 no longer in schedule")]


def test_duplicate_managed_events_keep_one(schedule, adopt):
    cal = synced(schedule, adopt)
    original = find(cal, "alpha/2027.1/eap2")
    copy_body = {k: v for k, v in original.items() if k not in ("id", "iCalUID", "created")}
    dup = cal.add(copy_body)
    p = plan_for(schedule, cal)
    assert [(c.action, c.event_id, c.reason) for c in p.changes] == [
        ("delete", dup["id"], "duplicate of alpha/2027.1/eap2")]


def test_recurring_series_is_one_delete_with_its_exceptions(schedule, adopt):
    cal = synced(schedule, adopt)
    master = cal.add({"summary": "Standup", "start": {"dateTime": "2027-01-04T09:00:00+01:00"},
                      "end": {"dateTime": "2027-01-04T09:15:00+01:00"}, "recurrence": ["RRULE:FREQ=DAILY"]})
    cal.add({"summary": "Standup (moved)", "recurringEventId": master["id"],
             "start": {"dateTime": "2027-01-05T10:00:00+01:00"}, "end": {"dateTime": "2027-01-05T10:15:00+01:00"}})
    p = plan_for(schedule, cal)
    assert [(c.action, c.event_id, c.reason) for c in p.changes] == [
        ("delete", master["id"], "recurring, not in schedule")]
    sync.apply_plan(p, cal)
    assert plan_for(schedule, cal).empty


def test_adoption_map_is_harmless_after_cutover(schedule, adopt):
    cal = synced(schedule, adopt)
    cal.add({"iCalUID": adopt["alpha/2027.1/eap1"] + ".copy", "summary": "Alpha IDE 2027.1 EAP 1",
             "start": {"date": "2027-01-19"}, "end": {"date": "2027-01-20"}})
    p = plan_for(schedule, cal, adopt)
    assert [c.action for c in p.changes] == ["delete"]


def test_output_format(schedule, adopt):
    code, text = run(schedule, seeded(), adopt=adopt)
    lines = text.splitlines()
    assert lines[0] == "Calendar 'fake': 24 event(s). Schedule: 20 milestone(s)."
    assert any(l.startswith("~ update  beta/2026.3/release") for l in lines)
    assert any(l.startswith("- delete  recurring, not in schedule") and '"Release sync"' in l for l in lines)


# --backup

def test_backup_saves_the_calendar_before_the_first_change(schedule, adopt, tmp_path):
    backup = tmp_path / "artifacts" / "before-sync.ics"
    cal = seeded()
    code, text = run(schedule, cal, apply=True, adopt=adopt, backup=backup)
    assert code == 0 and f"Saved the 24 event(s) as they were to {backup}" in text
    assert text.index("Saved the") < text.index("Applied")
    # It reads back as the export the calendar was seeded from: titles, dates, times, descriptions, series.
    assert convert.read_ics(backup, "Europe/Berlin") == convert.read_ics(ICS, "Europe/Berlin")

    def series(path):
        ev = next(e for e in icalendar.Calendar.from_ical(path.read_bytes()).walk("VEVENT") if "RRULE" in e)
        return ev["RRULE"].to_ical(), ev["DTSTART"].to_ical(), ev["DTSTART"].params["TZID"]
    assert series(backup) == series(ICS)


@pytest.mark.parametrize("case", ["dry run", "nothing to do", "refused"])
def test_backup_only_when_the_calendar_is_about_to_change(schedule, adopt, tmp_path, case):
    backup = tmp_path / "before-sync.ics"
    if case == "dry run":
        run(schedule, seeded(), adopt=adopt, backup=backup)
    elif case == "nothing to do":
        run(schedule, synced(schedule, adopt), apply=True, backup=backup)
    else:   # without the adoption map: too many deletes
        assert run(schedule, seeded(), apply=True, backup=backup)[0] == sync.EXIT_TOO_MANY_DELETES
    assert not backup.exists()


def test_backup_keeps_a_moved_occurrence_with_its_series():
    berlin = {"timeZone": "Europe/Berlin"}
    master = {"id": "m", "iCalUID": "standup@x", "summary": "Standup",
              "start": {"dateTime": "2027-01-04T09:00:00+01:00", **berlin},
              "end": {"dateTime": "2027-01-04T09:15:00+01:00", **berlin},
              "recurrence": ["RRULE:FREQ=DAILY", "EXDATE;TZID=Europe/Berlin:20270106T090000"]}
    moved = {"id": "m_20270105", "iCalUID": "standup@x", "recurringEventId": "m", "summary": "Standup (moved)",
             "originalStartTime": {"dateTime": "2027-01-05T09:00:00+01:00", **berlin},
             "start": {"dateTime": "2027-01-05T10:00:00+01:00", **berlin},
             "end": {"dateTime": "2027-01-05T10:15:00+01:00", **berlin}}
    cal = icalendar.Calendar.from_ical(sync.backup_ics([master, moved]))
    a, b = cal.walk("VEVENT")
    assert a["UID"] == b["UID"] == "standup@x"
    assert "EXDATE" in a and "RECURRENCE-ID" not in a
    assert b["RECURRENCE-ID"].dt == dt.datetime(2027, 1, 5, 9, tzinfo=ZoneInfo("Europe/Berlin"))
    assert [tz["TZID"] for tz in cal.walk("VTIMEZONE")] == ["Europe/Berlin"]


def test_cli_refuses_an_invalid_or_empty_schedule(tmp_path, monkeypatch, capsys):
    (tmp_path / "schedule").mkdir()
    monkeypatch.chdir(tmp_path)
    assert sync.main(["--calendar", "unused"]) == 2
    assert "Refusing to sync" in capsys.readouterr().out


@pytest.mark.parametrize("remote, expected", [
    ("https://github.com/owner/repo.git", "https://github.com/owner/repo/blob/main/schedule"),
    ("git@github.com:owner/repo.git", "https://github.com/owner/repo/blob/main/schedule"),
    ("https://example.com/owner/repo.git", "schedule"),
    (None, "schedule"),
])
def test_event_link_comes_from_the_git_remote(tmp_path, monkeypatch, remote, expected):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    if remote:
        subprocess.run(["git", "-C", str(tmp_path), "remote", "add", "origin", remote], check=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("RELEASE_SYNC_SOURCE_URL", raising=False)
    assert sync.default_source_url() == expected
    monkeypatch.setenv("RELEASE_SYNC_SOURCE_URL", "https://elsewhere/schedule")
    assert sync.default_source_url() == "https://elsewhere/schedule"
