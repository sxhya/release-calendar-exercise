"""Conversion of the messy sample export."""
import datetime as dt

import pytest
from conftest import ROOT, TODAY, check

from release_calendar import convert

ICS = ROOT / "sample" / "calendar-export.ics"
FIXES = ROOT / "sample" / "conversion-fixes.yaml"


@pytest.fixture
def converted(tmp_path):
    def _convert(apply_fixes=True):
        out = tmp_path / ("fixed" if apply_fixes else "raw")
        adoption = tmp_path / f"adoption-{apply_fixes}.yaml"
        report = convert.run(ICS, FIXES, out, adoption, apply_fixes=apply_fixes)
        return out, adoption, report
    return _convert


def test_unfixed_conversion_has_exactly_the_three_planted_problems(converted):
    out, _, _ = converted(apply_fixes=False)
    problems = check(out, today=TODAY)
    assert sorted(p.rule for p in problems) == ["duplicate-version", "eap-numbering", "version-year"]
    msgs = {p.rule: p.message for p in problems}
    assert msgs["duplicate-version"].startswith("Alpha IDE 2026.3 is released twice on 2026-12-08")
    assert msgs["eap-numbering"] == "Beta Studio 2027.1: EAP numbers jump from 1 to 3."
    assert msgs["version-year"] == "Beta Studio 2072.1 EAP 2 is dated 2027-02-04, far from version year 2072."


def test_fixed_conversion_matches_committed_files(converted):
    out, adoption, _ = converted()
    produced = sorted(p.name for p in out.iterdir())
    committed = sorted(p.name for p in (ROOT / "schedule").glob("*.yaml"))
    assert produced == committed == ["alpha.yaml", "beta.yaml"]
    for name in produced:
        assert (out / name).read_bytes() == (ROOT / "schedule" / name).read_bytes(), name
    assert adoption.read_bytes() == (ROOT / "sample" / "adoption.yaml").read_bytes()
    assert check(out, today=TODAY) == []


def test_adoption_maps_every_milestone_to_its_source_event(converted):
    _, adoption, _ = converted()
    rows = dict(l.split(": ") for l in adoption.read_text().splitlines() if not l.startswith("#"))
    assert len(rows) == 11
    # the skip rule: EAP 4's event becomes EAP 3; the second 2026.3 release event becomes Beta's
    assert rows["alpha/2027.1/eap3"] == "0e4hm7c1rq6v3kt9b2sn8dj5ou@google.com"
    assert rows["beta/2026.3/release"] == "1p0d8s5e3u7j2b9k6lm4ahc0rg@google.com"
    assert "8rd1k4n7hv2c9qe5tm0bs3go6j@google.com" not in rows.values()   # the SKIPPED event


def test_report_names_every_decision(converted):
    _, _, report = converted()
    assert "Converted" in report and "11 milestone(s) for 2 product(s)" in report
    deleted = report.split("Not milestones (the sync will delete them):")[1].split("\n\n")[0]
    for title in ("Release sync", "Alpha IDE 2026.3 retro", "Office closed"):
        assert f'"{title}"' in deleted
    assert '"SKIPPED: Alpha IDE 2027.1 EAP 3"' in report
    assert "Alpha IDE 2027.1 EAP 4 becomes EAP 3" in report
    assert "Beta Studio 2072.1 EAP 2 -> Beta Studio 2027.1 EAP 2" in report
    assert "Alpha IDE 2026.3 Release -> Beta Studio 2026.3 Release" in report
    assert "must be confirmed by the product owners" in report


def test_unfixed_report_flags_the_duplicate(converted):
    _, _, report = converted(apply_fixes=False)
    assert "Duplicates (kept both" in report and "Beta Studio 2026.3 GA." in report


@pytest.mark.parametrize("title, expected", [
    ("Alpha IDE 2027.1 EAP 1", ("Alpha IDE", "2027.1", "1", None, False)),
    ("Alpha 2027.1 EAP2", ("Alpha", "2027.1", "2", None, False)),
    ("[Beta Studio] 2027.1 EAP #1", ("Beta Studio", "2027.1", "1", None, False)),
    ("beta studio 2027.1 eap 4", ("beta studio", "2027.1", "4", None, False)),
    ("Beta Studio 2027.1 – Release", ("Beta Studio", "2027.1", None, "Release", False)),
    ("SKIPPED: Alpha IDE 2027.1 EAP 3", ("Alpha IDE", "2027.1", "3", None, True)),
    ("Beta Studio 2072.1 EAP 2", ("Beta Studio", "2072.1", "2", None, False)),
])
def test_title_variants_parse(title, expected):
    m = convert.TITLE_RE.match(title)
    assert m, title
    assert (m["product"], m["version"], m["n"], m["release"], bool(m["skipped"])) == expected


@pytest.mark.parametrize("title", ["Alpha IDE 2026.3 retro", "Release sync", "Office closed",
                                   "Alpha IDE 2027.1 EAP 1 go/no-go"])
def test_non_milestone_titles_do_not_parse(title):
    assert not convert.TITLE_RE.match(title)


@pytest.mark.parametrize("day, n, expected", [
    (dt.date(2027, 1, 19), 2, dt.date(2027, 1, 15)),   # Tue -> Fri, across the weekend
    (dt.date(2027, 3, 30), 5, dt.date(2027, 3, 23)),   # Tue -> previous Tue
    (dt.date(2027, 1, 21), 2, dt.date(2027, 1, 19)),   # Thu -> Tue
    (dt.date(2027, 1, 18), 1, dt.date(2027, 1, 15)),   # Mon -> Fri
])
def test_working_days_before(day, n, expected):
    assert convert.working_days_before(day, n) == expected


def test_timed_event_uses_its_local_date():
    sources = {s.title: s for s in convert.read_ics(ICS, "Europe/Berlin")}
    s = sources["[Beta Studio] 2027.1 EAP #1"]
    assert s.timed and s.start == dt.date(2027, 1, 21) and s.days == 1
    assert sources["Release sync"].recurring
    assert sources["Office closed"].days == 9


def test_fix_for_unknown_uid_is_rejected(tmp_path):
    fixes = tmp_path / "fixes.yaml"
    fixes.write_text(FIXES.read_text().replace("2m5e9s1dq8h4v0ck7tb3ngr6lu@google.com", "nope@google.com"))
    with pytest.raises(SystemExit, match="no event with UID nope@google.com"):
        convert.run(ICS, fixes, tmp_path / "out", None)
