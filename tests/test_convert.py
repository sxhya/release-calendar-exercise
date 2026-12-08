import datetime as dt

import pytest
from conftest import CONVERTED, ROOT

from release_calendar import convert, model

ICS = ROOT / "sample" / "calendar-export.ics"
FIXES = ROOT / "sample" / "conversion-fixes.yaml"


def test_conversion_output_is_unchanged(tmp_path):
    convert.run(ICS, FIXES, tmp_path / "schedule", tmp_path / "adoption.yaml")
    for name in ("alpha.yaml", "beta.yaml"):
        assert (tmp_path / "schedule" / name).read_text() == (CONVERTED / name).read_text()
    assert (tmp_path / "adoption.yaml").read_text() == (ROOT / "sample" / "adoption.yaml").read_text()


def test_adoption_follows_the_fixes_and_the_skip_rule(tmp_path):
    convert.run(ICS, FIXES, tmp_path / "out", tmp_path / "adoption.yaml")
    rows = dict(l.split(": ") for l in (tmp_path / "adoption.yaml").read_text().splitlines() if not l.startswith("#"))
    assert len(rows) == 20
    assert rows["alpha/2027.1/eap3"] == "0e4hm7c1rq6v3kt9b2sn8dj5ou@google.com"     # was "EAP 4"
    assert rows["beta/2026.3/release"] == "1p0d8s5e3u7j2b9k6lm4ahc0rg@google.com"   # the copied event
    assert "8rd1k4n7hv2c9qe5tm0bs3go6j@google.com" not in rows.values()              # the SKIPPED event
    assert {"alpha/2027.1/rc2", "alpha/2027.1.1/release", "beta/2026.3.1/release"} <= rows.keys()


def test_report(tmp_path):
    report = convert.run(ICS, FIXES, tmp_path / "out")
    assert report.startswith("20 milestone(s) for 2 product(s).")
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
    ("Alpha IDE 2027.1.1 Release", ("Alpha IDE", "2027.1.1", None, "Release", False)),
    ("Alpha 2026.3.1 RC1", ("Alpha", "2026.3.1", "1", None, False)),
    ("Alpha IDE 2027.1 RC #2", ("Alpha IDE", "2027.1", "2", None, False)),
    ("beta studio 2027.1 release candidate 2", ("beta studio", "2027.1", "2", None, False)),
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


@pytest.mark.parametrize("title, kind", [("Alpha IDE 2027.1 EAP 1", "eap"), ("Alpha IDE 2027.1 RC 1", "rc"),
                                         ("Alpha IDE 2027.1 Release Candidate 1", "rc"),
                                         ("Alpha IDE 2027.1 Release", "release")])
def test_title_kind(title, kind):
    m = convert.TITLE_RE.match(title)
    assert ("eap" if m["eap"] else "rc" if m["rc"] else "release") == kind


def test_repository_and_branches(tmp_path):
    convert.run(ICS, FIXES, tmp_path)
    schedule, problems = model.load_schedule(tmp_path)
    assert problems == []
    branches = {(p.id, v.version): v.branch for p in schedule.products for v in p.versions}
    assert branches[("alpha", "2027.1")] == branches[("alpha", "2027.1.1")] == "release/2027.1"
    assert branches[("beta", "2026.3.1")] == "263"     # quoted in the file, so it stays a string
    assert {p.id: p.repository for p in schedule.products} == {"alpha": "example/alpha-ide",
                                                               "beta": "example/beta-studio"}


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


def test_messy_report(tmp_path):
    messy = ROOT / "sample" / "messy"
    report = convert.run(messy / "calendar-export.ics", messy / "conversion-fixes.yaml", tmp_path)
    assert report.startswith("34 milestone(s) for 3 product(s).")
    for text in ("Gamma Designer 2027.1 RC 3 becomes RC 2",              # the skip rule, for an RC
                 '"Beta Stuido 2026.3.1 RC1" -> "Beta Studio 2026.3.1 RC 1"',   # a misspelling, via an alias
                 '"GAMMA 2027.1 — EAP 1" -> "Gamma Designer 2027.1 EAP 1"',
                 '"Beta Studio 2027.1 RC2" duplicates the event of 2027-03-25',
                 '"[GD] 2027.1 RC 3"', '"Release notes review" (recurring)', '"Alpha IDE 2027.1 bug bash"',
                 '"Gamma Designer 2027.1 kickoff" (not an EAP, RC or release title)'):
        assert text in report


@pytest.mark.parametrize("description, expected", [
    ("Release notes: x\nBranch: release/2026.3", ("Release notes: x", "release/2026.3", None)),
    ("branch = 271-stable\nMoved.", ("Moved.", "271-stable", None)),
    ("Repo: github.com/example/beta-studio", ("", None, "example/beta-studio")),
    ("Repository: https://github.com/example/gamma.git", ("", None, "example/gamma")),
    ("Repository: git@github.com:example/gamma.git", ("", None, "example/gamma")),
    ("Branch: 271 (https://github.com/example/beta-studio/tree/271)", ("", "271", None)),   # the sync's own line
    ("The branch: is cut on Friday", ("The branch: is cut on Friday", None, None)),
])
def test_stated_sources(description, expected):
    assert convert.stated_sources(description) == expected


def test_stated_lines_leave_the_note(tmp_path):
    convert.run(ICS, FIXES, tmp_path)
    alpha = (tmp_path / "alpha.yaml").read_text()
    assert "Go/no-go meeting the day before.\n" in alpha and "Branch:" not in alpha and "Repo:" not in alpha


def test_messy_branches_and_repositories(tmp_path):
    messy = ROOT / "sample" / "messy"
    report = convert.run(messy / "calendar-export.ics", messy / "conversion-fixes.yaml", tmp_path)
    schedule, _ = model.load_schedule(tmp_path)
    branches = {(p.id, v.version): v.branch for p in schedule.products for v in p.versions}
    assert branches[("alpha", "2027.1.1")] == "release/2027.1.x"     # stated, replaces the convention
    assert branches[("beta", "2027.1")] == "271"                     # conflict: the release event wins
    assert branches[("beta", "2027.1.1")] == "271"                   # an update follows its major version
    assert {p.id: p.repository for p in schedule.products}["gamma"] == "example/gamma-designer"
    for text in ('Alpha IDE 2027.1.1: branch release/2027.1.x from "Alpha IDE 2027.1.1 Release", '
                 "not release/2027.1 by convention.",
                 'Beta Studio 2027.1: conflicting branches (2027-03-30 "Beta Studio 2027.1 RC2" says 271-stable; '
                 '2027-04-08 "Beta Studio 2027.1 – Release" says 271). Used 271',
                 '"Gamma Designer 2027.1 Release" says repository example/gamma; '
                 "kept example/gamma-designer from the fixes file."):
        assert text in report


def test_stated_branch_of_a_major_version_carries_to_its_updates(tmp_path):
    ics = tmp_path / "in.ics"
    ics.write_bytes(b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" + b"".join(
        b"BEGIN:VEVENT\r\nUID:%d\r\nDTSTART;VALUE=DATE:%s\r\nSUMMARY:%s\r\nDESCRIPTION:%s\r\nEND:VEVENT\r\n"
        % (i, day, title, desc) for i, (day, title, desc) in enumerate([
            (b"20270330", b"Alpha IDE 2027.1 Release", b"Branch: main-271"),
            (b"20270420", b"Alpha IDE 2027.1.1 Release", b"")])) + b"END:VCALENDAR\r\n")
    fixes = tmp_path / "fixes.yaml"
    fixes.write_text("products:\n  - {id: alpha, name: Alpha IDE, branch_pattern: 'release/{year}.{minor}'}\n")
    convert.run(ics, fixes, tmp_path / "out")
    [p] = model.load_schedule(tmp_path / "out")[0].products
    assert [v.branch for v in p.versions] == ["main-271", "main-271"]


def test_fix_for_unknown_event_is_rejected(tmp_path):
    fixes = tmp_path / "fixes.yaml"
    fixes.write_text(FIXES.read_text().replace("2m5e9s1dq8h4v0ck7tb3ngr6lu@google.com", "nope@google.com"))
    with pytest.raises(SystemExit, match="no event with UID nope@google.com"):
        convert.run(ICS, fixes, tmp_path / "out")
