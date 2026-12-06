import datetime as dt

import pytest
from conftest import ROOT

from release_calendar import convert

ICS = ROOT / "sample" / "calendar-export.ics"
FIXES = ROOT / "sample" / "conversion-fixes.yaml"


def test_conversion_reproduces_committed_files(tmp_path):
    convert.run(ICS, FIXES, tmp_path / "schedule", tmp_path / "adoption.yaml")
    for name in ("alpha.yaml", "beta.yaml"):
        assert (tmp_path / "schedule" / name).read_text() == (ROOT / "schedule" / name).read_text()
    assert (tmp_path / "adoption.yaml").read_text() == (ROOT / "sample" / "adoption.yaml").read_text()


def test_adoption_follows_the_fixes_and_the_skip_rule(tmp_path):
    convert.run(ICS, FIXES, tmp_path / "out", tmp_path / "adoption.yaml")
    rows = dict(l.split(": ") for l in (tmp_path / "adoption.yaml").read_text().splitlines() if not l.startswith("#"))
    assert len(rows) == 11
    assert rows["alpha/2027.1/eap3"] == "0e4hm7c1rq6v3kt9b2sn8dj5ou@google.com"     # was "EAP 4"
    assert rows["beta/2026.3/release"] == "1p0d8s5e3u7j2b9k6lm4ahc0rg@google.com"   # the copied event
    assert "8rd1k4n7hv2c9qe5tm0bs3go6j@google.com" not in rows.values()              # the SKIPPED event


def test_report(tmp_path):
    report = convert.run(ICS, FIXES, tmp_path / "out")
    assert report.startswith("11 milestone(s) for 2 product(s).")
    for text in ('"Release sync" (recurring)', '"Alpha IDE 2026.3 retro"', '"Office closed"',
                 '"SKIPPED: Alpha IDE 2027.1 EAP 3"', "Alpha IDE 2027.1 EAP 4 becomes EAP 3",
                 "Beta Studio 2072.1 EAP 2 -> Beta Studio 2027.1 EAP 2",
                 "Alpha IDE 2026.3 Release -> Beta Studio 2026.3 Release", "To be confirmed by the product owners"):
        assert text in report


def test_report_without_fixes_flags_the_duplicate(tmp_path):
    report = convert.run(ICS, FIXES, tmp_path / "out", apply_fixes=False)
    assert "Duplicates" in report and "Beta Studio 2026.3 GA." in report


@pytest.mark.parametrize("title, expected", [
    ("Alpha IDE 2027.1 EAP 1", ("Alpha IDE", "2027.1", "1", None, False)),
    ("Alpha 2027.1 EAP2", ("Alpha", "2027.1", "2", None, False)),
    ("[Beta Studio] 2027.1 EAP #1", ("Beta Studio", "2027.1", "1", None, False)),
    ("beta studio 2027.1 eap 4", ("beta studio", "2027.1", "4", None, False)),
    ("Beta Studio 2027.1 – Release", ("Beta Studio", "2027.1", None, "Release", False)),
    ("SKIPPED: Alpha IDE 2027.1 EAP 3", ("Alpha IDE", "2027.1", "3", None, True)),
])
def test_title_variants(title, expected):
    m = convert.TITLE_RE.match(title)
    assert (m["product"], m["version"], m["n"], m["release"], bool(m["skipped"])) == expected


@pytest.mark.parametrize("title", ["Alpha IDE 2026.3 retro", "Release sync", "Office closed",
                                   "Alpha IDE 2027.1 EAP 1 go/no-go"])
def test_non_milestone_titles(title):
    assert not convert.TITLE_RE.match(title)


@pytest.mark.parametrize("day, n, expected", [
    (dt.date(2027, 1, 19), 2, dt.date(2027, 1, 15)),   # across a weekend
    (dt.date(2027, 3, 30), 5, dt.date(2027, 3, 23)),
    (dt.date(2027, 1, 18), 1, dt.date(2027, 1, 15)),
])
def test_working_days_before(day, n, expected):
    assert convert.working_days_before(day, n) == expected


def test_reading_the_export():
    sources = {s.title: s for s in convert.read_ics(ICS, "Europe/Berlin")}
    timed = sources["[Beta Studio] 2027.1 EAP #1"]
    assert timed.timed and timed.start == dt.date(2027, 1, 21)
    assert sources["Release sync"].recurring
    assert sources["Office closed"].days == 9


def test_fix_for_unknown_event_is_rejected(tmp_path):
    fixes = tmp_path / "fixes.yaml"
    fixes.write_text(FIXES.read_text().replace("2m5e9s1dq8h4v0ck7tb3ngr6lu@google.com", "nope@google.com"))
    with pytest.raises(SystemExit, match="no event with UID nope@google.com"):
        convert.run(ICS, fixes, tmp_path / "out")
