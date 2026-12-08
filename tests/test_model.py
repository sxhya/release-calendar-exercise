import datetime as dt

import pytest
from conftest import CONVERTED, find, write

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


@pytest.fixture
def load(tmp_path):
    def _load(text, name="alpha.yaml"):
        schedule, problems = model.load_schedule(write(tmp_path, {name: text}))
        return problems
    return _load


def test_good_file(tmp_path):
    schedule, problems = model.load_schedule(write(tmp_path, {"alpha.yaml": GOOD}))
    assert problems == []
    [(p, v, eap), (_, _, rel)] = list(schedule.milestones())
    assert p.key(v, eap) == "alpha/2027.1/eap1" and p.key(v, rel) == "alpha/2027.1/release"
    assert p.title(v, eap) == "Alpha IDE 2027.1 EAP 1"
    assert (eap.freeze, eap.date, eap.line) == (dt.date(2027, 1, 15), dt.date(2027, 1, 19), 6)


def test_converted_sample_loads():
    schedule, problems = model.load_schedule(CONVERTED)
    assert problems == []
    assert sum(1 for _ in schedule.milestones()) == 20


def test_unquoted_version_is_rejected(load):
    [p] = find(load(GOOD.replace('"2027.1"', "2026.10")), "version-format", line=4)
    assert "must be a quoted string" in p.message
    assert "2026.10 would become 2026.1" in p.hint


def test_version_not_year_dot_n(load):
    assert find(load(GOOD.replace('"2027.1"', '"27.1"')), "version-format", line=4,
                phrase="not in the form YEAR.N or YEAR.N.U")


def test_update_version(tmp_path):
    text = GOOD.replace('"2027.1"\n    eaps:\n      - {n: 1,', '"2027.1.2"\n    rcs:\n      - {n: 1,')
    schedule, problems = model.load_schedule(write(tmp_path, {"alpha.yaml": text}))
    assert problems == []
    [p] = schedule.products
    [v] = p.versions
    [(_, _, rc), (_, _, rel)] = list(schedule.milestones())
    assert v.number() == (2027, 1, 2) and v.major == (2027, 1)
    assert p.key(v, rc) == "alpha/2027.1.2/rc1" and p.title(v, rc) == "Alpha IDE 2027.1.2 RC 1"
    assert p.key(v, rel) == "alpha/2027.1.2/release"


def test_major_version_number_has_update_zero(tmp_path):
    schedule, _ = model.load_schedule(write(tmp_path, {"alpha.yaml": GOOD}))
    assert schedule.products[0].versions[0].number() == (2027, 1, 0)


def test_zero_update_is_written_without_it(load):
    [p] = find(load(GOOD.replace('"2027.1"', '"2027.1.0"')), "version-format", line=4)
    assert "must be written as '2027.1'" in p.message


def test_milestones_are_eaps_then_rcs_then_release(tmp_path):
    text = GOOD.replace("    release:", "    rcs:\n      - {n: 1, freeze: 2027-03-12, date: 2027-03-16}\n    release:")
    schedule, problems = model.load_schedule(write(tmp_path, {"alpha.yaml": text}))
    assert problems == []
    assert [p.key(v, m) for p, v, m in schedule.milestones()] == \
        ["alpha/2027.1/eap1", "alpha/2027.1/rc1", "alpha/2027.1/release"]


def test_repository_and_branch_are_loaded(tmp_path):
    text = GOOD.replace("name: Alpha IDE\n", "name: Alpha IDE\nrepository: example/alpha-ide\n") \
               .replace('"2027.1"\n', '"2027.1"\n    branch: "271"\n')
    schedule, problems = model.load_schedule(write(tmp_path, {"alpha.yaml": text}))
    assert problems == []
    [p] = schedule.products
    assert (p.repository, p.versions[0].branch) == ("example/alpha-ide", "271")


def test_repository_and_branch_are_optional(tmp_path):
    schedule, problems = model.load_schedule(write(tmp_path, {"alpha.yaml": GOOD}))
    assert problems == []
    assert (schedule.products[0].repository, schedule.products[0].versions[0].branch) == (None, None)


def test_duplicate_yaml_key(load):
    [p] = load(GOOD.replace("name: Alpha IDE\n", "name: Alpha IDE\nname: Alpha\n"))
    assert (p.rule, p.line) == ("yaml", 3)
    assert "'name' appears twice" in p.message and "first on line 2" in p.message


def test_invalid_yaml(load):
    [p] = load("product: alpha\nname: [Alpha\n")
    assert p.rule == "yaml" and "not valid YAML" in p.message


def test_unknown_field_with_suggestion(load):
    problems = load(GOOD.replace("{n: 1, freeze:", "{n: 1, freez:"))
    [p] = find(problems, "structure", line=6, phrase="unknown field 'freez'")
    assert "Did you mean 'freeze'?" in p.hint
    assert find(problems, "structure", line=6, phrase="required field 'freeze' is missing")


def test_unknown_field_without_suggestion(load):
    [p] = find(load(GOOD.replace("release: {", "release: {owner: bob, ")), "structure", phrase="'owner'")
    assert "Allowed fields: date, freeze, note." in p.hint


@pytest.mark.parametrize("value, phrase", [("2027-02-30", "is not a real date"), ("2027-1-19", "is not a date")])
def test_bad_dates(load, value, phrase):
    [p] = find(load(GOOD.replace("date: 2027-01-19", f"date: {value}")), "structure", line=6)
    assert phrase in p.message and "Alpha IDE 2027.1 EAP 1" in p.message


def test_product_id_must_match_file_name(load):
    [p] = find(load(GOOD.replace("product: alpha", "product: gamma")), "structure", line=1)
    assert "does not match the file name 'alpha.yaml'" in p.message


def test_product_id_format(load):
    assert find(load(GOOD.replace("product: alpha", "product: Alpha"), "Alpha.yaml"), "structure",
                phrase="product ID 'Alpha' is not valid")


def test_missing_field(load):
    assert find(load("product: alpha\nversions: []\n"), "structure", phrase="required field 'name' is missing")


def test_eap_number_must_be_positive(load):
    assert find(load(GOOD.replace("{n: 1,", "{n: first,")), "eap-numbering", line=6, phrase="positive whole number")


def test_rc_number_must_be_positive(load):
    assert find(load(GOOD.replace("eaps:", "rcs:").replace("{n: 1,", "{n: 0,")), "rc-numbering", line=6,
                phrase="RC number must be a positive whole number")


def test_empty_directory(tmp_path):
    _, problems = model.load_schedule(tmp_path)
    assert "no schedule files" in problems[0].message


def test_problem_format():
    p = model.Problem("x", "schedule/a.yaml", 7, "broken.", "fix it\nlike this")
    assert p.format() == "schedule/a.yaml:7: error: broken.\n    fix it\n    like this"
