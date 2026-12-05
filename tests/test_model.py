"""Loading: structure, YAML traps and line numbers."""
import datetime as dt

from conftest import ROOT, find

from release_calendar import model

GOOD = """
product: alpha
name: Alpha IDE
versions:
  - version: "2027.1"
    eaps:
      - {n: 1, freeze: 2027-01-15, date: 2027-01-19}
    release: {freeze: 2027-03-23, date: 2027-03-30}
"""


def test_good_file_loads_with_keys_and_titles(run, tmp_path):
    assert run({"alpha.yaml": GOOD}) == []
    schedule, problems = model.load_schedule(tmp_path / "head")
    assert problems == []
    [(p, v, eap), (_, _, rel)] = list(schedule.milestones())
    assert p.key(v, eap) == "alpha/2027.1/eap1"
    assert p.key(v, rel) == "alpha/2027.1/release"
    assert p.title(v, eap) == "Alpha IDE 2027.1 EAP 1"
    assert eap.freeze == dt.date(2027, 1, 15) and eap.date == dt.date(2027, 1, 19)
    assert eap.line == 6


def test_committed_schedule_loads_cleanly():
    schedule, problems = model.load_schedule(ROOT / "schedule", ROOT)
    assert problems == []
    assert sorted(p.id for p in schedule.products) == ["alpha", "beta"]
    assert sum(1 for _ in schedule.milestones()) == 11


def test_unquoted_version_float_trap(run):
    problems = run({"alpha.yaml": GOOD.replace('"2027.1"', "2026.10")})
    [p] = find(problems, "version-format", line=4)
    assert "must be a quoted string" in p.message
    assert 'version: "2026.1"' in p.hint          # what YAML actually read
    assert "2026.10 would become 2026.1" in p.hint


def test_unquoted_version_that_looks_fine_is_still_rejected(run):
    problems = run({"alpha.yaml": GOOD.replace('"2027.1"', "2027.1")})
    assert find(problems, "version-format", line=4, phrase="quoted")


def test_version_not_year_dot_n(run):
    problems = run({"alpha.yaml": GOOD.replace('"2027.1"', '"27.1"')})
    assert find(problems, "version-format", line=4, phrase="not in the form YEAR.N")


def test_duplicate_yaml_key(run):
    text = GOOD.replace("name: Alpha IDE\n", "name: Alpha IDE\nname: Alpha\n")
    [p] = run({"alpha.yaml": text})
    assert p.rule == "yaml" and p.line == 3
    assert "'name' appears twice" in p.message and "first on line 2" in p.message
    assert "keeps only the last one silently" in p.hint


def test_invalid_yaml_syntax(run):
    [p] = run({"alpha.yaml": "product: alpha\nname: [Alpha\n"})
    assert p.rule == "yaml" and "not valid YAML" in p.message


def test_unknown_field_did_you_mean(run):
    problems = run({"alpha.yaml": GOOD.replace("{n: 1, freeze:", "{n: 1, freez:")})
    [p] = find(problems, "structure", line=6, phrase="unknown field 'freez'")
    assert "Did you mean 'freeze'?" in p.hint
    # and the now-missing freeze is reported too
    assert find(problems, "structure", line=6, phrase="required field 'freeze' is missing")


def test_unknown_field_without_close_match_lists_allowed(run):
    problems = run({"alpha.yaml": GOOD.replace("release: {", "release: {owner: bob, ")})
    [p] = find(problems, "structure", phrase="unknown field 'owner'")
    assert "Allowed fields: date, freeze, note." in p.hint


def test_invalid_calendar_date(run):
    problems = run({"alpha.yaml": GOOD.replace("date: 2027-01-19", "date: 2027-02-30")})
    [p] = find(problems, "structure", line=6)
    assert "'2027-02-30' is not a real date" in p.message
    assert "Alpha IDE 2027.1 EAP 1" in p.message


def test_badly_formatted_date(run):
    problems = run({"alpha.yaml": GOOD.replace("date: 2027-01-19", "date: 2027-1-19")})
    [p] = find(problems, "structure", line=6, phrase="is not a date")
    assert "YYYY-MM-DD" in p.hint


def test_product_id_must_match_filename(run):
    problems = run({"alpha.yaml": GOOD.replace("product: alpha", "product: gamma")})
    [p] = find(problems, "structure", line=1, phrase="does not match the file name 'alpha.yaml'")
    assert "gamma.yaml" in p.hint


def test_product_id_format(run):
    problems = run({"Alpha.yaml": GOOD.replace("product: alpha", "product: Alpha")})
    assert find(problems, "structure", line=1, phrase="product ID 'Alpha' is not valid")


def test_missing_required_fields(run):
    problems = run({"alpha.yaml": "product: alpha\nversions: []\n"})
    assert find(problems, "structure", line=1, phrase="required field 'name' is missing")


def test_eap_number_must_be_positive_int(run):
    problems = run({"alpha.yaml": GOOD.replace("{n: 1,", "{n: first,")})
    assert find(problems, "eap-numbering", line=6, phrase="positive whole number")


def test_empty_directory(tmp_path):
    _, problems = model.load_schedule(tmp_path)
    assert problems and "no schedule files" in problems[0].message


def test_problem_format_includes_location_and_hint():
    p = model.Problem("x", "schedule/a.yaml", 7, "broken.", "fix it\nlike this")
    assert p.format() == "schedule/a.yaml:7: error: broken.\n    fix it\n    like this"
