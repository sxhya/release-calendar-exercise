import datetime as dt
import subprocess

import pytest
from conftest import CONVERTED, ROOT, find, write

from release_calendar import convert, model, validate

TODAY = dt.date(2026, 12, 5)


def check(directory, base=None, today=TODAY):
    schedule, problems = model.load_schedule(directory, directory)
    base_schedule = model.load_schedule(base)[0] if base else None
    return validate.validate(schedule, problems, base=base_schedule, today=today)


@pytest.fixture
def run(tmp_path):
    """run({"alpha.yaml": "..."}, base={...}, today=...) -> problems"""
    def _run(files, base=None, today=TODAY):
        head = write(tmp_path / "head", files)
        return check(head, write(tmp_path / "base", base) if base is not None else None, today)
    return _run

# Line numbers below refer to this layout.
ALPHA = """
product: alpha
name: Alpha IDE
versions:
  - version: "2027.1"
    eaps:
      - {n: 1, freeze: 2027-01-15, date: 2027-01-19}
      - {n: 2, freeze: 2027-01-29, date: 2027-02-02}
      - {n: 3, freeze: 2027-02-26, date: 2027-03-02}
    release: {freeze: 2027-03-23, date: 2027-03-30}
"""
#  line 4: - version "2027.1";  6/7/8: EAP 1/2/3;  9: release

NEXT = """
  - version: "2027.2"
    eaps:
      - {n: 1, freeze: 2027-05-03, date: 2027-05-05}
    release: {freeze: 2027-07-13, date: 2027-07-20}
"""
#  appended to ALPHA: line 10: - version "2027.2";  12: EAP 1;  13: release


def alpha(*replacements, extra=""):
    text = ALPHA
    for old, new in replacements:
        assert old in text, old
        text = text.replace(old, new)
    return {"alpha.yaml": text + extra.lstrip("\n")}


errors = validate.errors


def test_baseline_is_clean(run):
    assert run(alpha()) == []
    assert run(alpha(extra=NEXT)) == []


def test_converted_sample_passes():
    assert check(CONVERTED) == []


def test_unfixed_conversion_has_exactly_the_three_planted_problems(tmp_path):
    convert.run(ROOT / "sample" / "calendar-export.ics", ROOT / "sample" / "conversion-fixes.yaml",
                tmp_path, apply_fixes=False)
    problems = check(tmp_path)
    assert sorted(p.rule for p in problems) == ["duplicate-version", "eap-numbering", "version-year"]
    msgs = {p.rule: p.message for p in problems}
    assert msgs["duplicate-version"].startswith("Alpha IDE 2026.3 is released twice on 2026-12-08")
    assert msgs["eap-numbering"] == "Beta Studio 2027.1: EAP numbers jump from 1 to 3."
    assert msgs["version-year"] == "Beta Studio 2072.1 EAP 2 is dated 2027-02-04, far from version year 2072."


MESSY = ROOT / "sample" / "messy"
MESSY_PROBLEMS = [   # (file, rule, message): what the messier export plants, with the reviewed fixes applied
    ("alpha.yaml", "rc-numbering", "Alpha IDE 2026.3.1: RC numbers jump from 1 to 3."),
    ("alpha.yaml", "version-order", "Alpha IDE 2026.3.2 is released on 2027-01-14, before 2026.3.1 (2027-01-21)."),
    ("alpha.yaml", "milestone-order", "Alpha IDE 2027.1.1 Release (2027-04-20) is not after RC 2 (2027-04-22)."),
    ("beta.yaml", "rc-numbering", "Beta Studio 2027.1: RC 2 appears twice (lines 35 and 36)."),
    ("beta.yaml", "version-order", "Beta Studio 2027.1.1 is released on 2027-03-31, before 2027.1 (2027-04-08)."),
    ("gamma.yaml", "milestone-order", "Gamma Designer 2027.1 RC 1 (2027-02-16) is not after EAP 2 (2027-02-23)."),
    ("gamma.yaml", "release-conflict", "Gamma Designer 2026.4.1 and 2027.1 are both released on 2027-04-15."),
    ("gamma.yaml", "version-format", "Gamma Designer: version '2026.4.0' must be written as '2026.4'."),   # sorts last
]


def test_messy_export_has_exactly_the_planted_problems(tmp_path):
    convert.run(MESSY / "calendar-export.ics", MESSY / "conversion-fixes.yaml", tmp_path)
    problems = check(tmp_path)
    assert [(p.file, p.rule, p.message) for p in problems] == MESSY_PROBLEMS


def test_messy_export_without_fixes_adds_the_three_original_problems(tmp_path):
    convert.run(MESSY / "calendar-export.ics", MESSY / "conversion-fixes.yaml", tmp_path, apply_fixes=False)
    rules = sorted(p.rule for p in check(tmp_path))
    assert rules == sorted([r for _, r, _ in MESSY_PROBLEMS] + ["duplicate-version", "eap-numbering", "version-year"])


TYPO = """
product: beta
name: Beta Studio
versions:
  - version: "2027.1"
    eaps:
      - {n: 1, freeze: 2027-01-19, date: 2027-01-21}
      - {n: 3, freeze: 2027-02-16, date: 2027-02-18}
    release: {freeze: 2027-04-01, date: 2027-04-08}

  - version: "2072.1"
    eaps:
      - {n: 2, freeze: 2027-02-02, date: 2027-02-04}
"""

CASES = {
    # rule: (files, line, phrase, severity)
    "yaml": (alpha(("name: Alpha IDE\n", "name: Alpha IDE\nname: Alpha\n")), 3, "appears twice", "error"),
    "structure": (alpha(("{n: 1, freeze:", "{n: 1, freez:")), 6, "unknown field 'freez'", "error"),
    "version-format": (alpha(('"2027.1"', "2027.10")), 4, "must be a quoted string", "error"),
    "duplicate-product": ({**alpha(), "beta.yaml": ALPHA.replace("product: alpha", "product: beta")},
                          1, "product name 'Alpha IDE' is also used in alpha.yaml", "error"),
    "duplicate-version": (alpha(extra=NEXT.replace('"2027.2"', '"2027.1"')), 10,
                          "Alpha IDE 2027.1 is listed twice (lines 4 and 10)", "error"),
    "version-year": ({"beta.yaml": TYPO}, 12, "far from version year 2072", "error"),
    "release-missing": (alpha(("    release: {freeze: 2027-03-23, date: 2027-03-30}\n", "")), 4,
                        "Alpha IDE 2027.1 has no release", "error"),
    "eap-numbering": (alpha(("{n: 3,", "{n: 4,")), 8, "EAP numbers jump from 2 to 4", "error"),
    "rc-numbering": (alpha(("    release:", "    rcs:\n      - {n: 2, freeze: 2027-03-12, date: 2027-03-16}\n"
                                           "    release:")), 10,
                     "RC numbers start at 2; the first RC must be RC 1", "error"),
    "milestone-order": (alpha(("freeze: 2027-01-29, date: 2027-02-02", "freeze: 2027-02-02, date: 2027-02-02")), 7,
                        "freeze 2027-02-02 is not before the publication date 2027-02-02", "error"),
    "version-order": (alpha(extra=NEXT.replace("freeze: 2027-07-13, date: 2027-07-20",
                                               "freeze: 2027-03-16, date: 2027-03-23")), 13,
                      "Alpha IDE 2027.2 is released on 2027-03-23, before 2027.1 (2027-03-30)", "error"),
    "release-conflict": (alpha(extra=NEXT.replace("freeze: 2027-07-13, date: 2027-07-20",
                                                  "freeze: 2027-03-23, date: 2027-03-30")), 13,
                         "Alpha IDE 2027.1 and 2027.2 are both released on 2027-03-30", "error"),
    "same-day": (alpha(extra=NEXT.replace("freeze: 2027-05-03, date: 2027-05-05",
                                          "freeze: 2027-03-26, date: 2027-03-30")), 12,
                 "2027.1 Release and 2027.2 EAP 1 are published on the same day, 2027-03-30", "warning"),
    "weekend": (alpha(("date: 2027-01-19", "date: 2027-01-23")), 6,
                "Alpha IDE 2027.1 EAP 1 is published on a Saturday, 2027-01-23", "warning"),
}


def test_every_rule_has_a_case():
    assert set(CASES) | {"history", "product-name"} == set(validate.RULES)   # these two need a base


@pytest.mark.parametrize("rule", sorted(CASES))
def test_rule_triggers_with_location_and_message(run, rule):
    files, line, phrase, severity = CASES[rule]
    problems = run(files)
    hits = find(problems, rule, line=line, phrase=phrase, severity=severity)
    assert hits, f"expected {rule} at line {line} with {phrase!r}, got:\n" + "\n".join(p.format() for p in problems)
    assert all(p.hint for p in hits), "every problem tells the author how to fix it"


def test_duplicate_product_id(run):
    problems = run({**alpha(), "beta.yaml": ALPHA.replace("Alpha IDE", "Beta Studio")})
    assert find(problems, "duplicate-product", phrase="product ID 'alpha' is also used in alpha.yaml")


def test_duplicate_version_same_day_says_released_twice(run):
    dup = '\n  - version: "2027.1"\n    release: {freeze: 2027-03-23, date: 2027-03-30}\n'
    problems = run(alpha(extra=dup))
    [p] = errors(problems)
    assert p.rule == "duplicate-version" and p.line == 10
    assert p.message == "Alpha IDE 2027.1 is released twice on 2027-03-30 (lines 4 and 10)."
    assert "move it to that product's file" in p.hint


def test_version_typo_root_cause_and_gap_hint(run):
    problems = run({"beta.yaml": TYPO})
    [year] = find(problems, "version-year")
    assert year.line == 12
    assert year.message == "Beta Studio 2072.1 EAP 2 is dated 2027-02-04, far from version year 2072."
    assert "Did you mean 2027.1? It has EAPs 1, 3." in year.hint
    [gap] = find(problems, "eap-numbering")
    assert gap.line == 7 and "jump from 1 to 3" in gap.message
    assert "2072.1 has an EAP 2" in gap.hint and "typo for 2027.1" in gap.hint
    # The phantom version gets no follow-on errors (no "has no release", no "starts at 2").
    assert len(errors(problems)) == 2


def test_version_typo_without_a_matching_version_suggests_from_date(run):
    problems = run(alpha(('"2027.1"', '"2072.1"')))
    [p] = errors(problems)
    assert p.rule == "version-year" and "Did you mean 2027.1?" in p.hint


def test_version_slipping_into_next_year_is_fine(run):
    files = alpha(('"2027.1"', '"2026.4"'))
    assert run(files) == []


def test_eap_numbers_must_start_at_one(run):
    problems = run(alpha(("{n: 1,", "{n: 0,"), ("{n: 2,", "{n: 5,"), ("{n: 3,", "{n: 6,")))
    # n: 0 is rejected as a number; the rest start at 5
    assert find(problems, "eap-numbering", line=6, phrase="positive whole number")
    assert find(problems, "eap-numbering", line=7, phrase="EAP numbers start at 5; the first EAP must be EAP 1")


def test_eap_jump_mentions_skip_rule(run):
    [p] = errors(run(alpha(("{n: 3,", "{n: 4,"))))
    assert "To skip an EAP, give it the dates of the next one" in p.hint
    assert "docs/1-schedule.md#faq" in p.hint


def test_duplicate_eap_number(run):
    problems = run(alpha(("{n: 3,", "{n: 2,")))
    assert find(problems, "eap-numbering", line=8, phrase="EAP 2 appears twice (lines 7 and 8)")


def test_eaps_out_of_order(run):
    problems = run(alpha(("{n: 1, freeze: 2027-01-15", "{n: 9, freeze: 2027-01-15"),
                         ("{n: 2,", "{n: 1,"), ("{n: 3,", "{n: 2,"), ("{n: 9,", "{n: 3,")))
    assert find(problems, "eap-numbering", line=6, phrase="not listed in number order (3, 1, 2)")


def test_eap_dates_out_of_order(run):
    problems = run(alpha(("freeze: 2027-01-29, date: 2027-02-02", "freeze: 2027-01-12, date: 2027-01-14")))
    assert find(problems, "milestone-order", line=7, phrase="EAP 2 (2027-01-14) is not after EAP 1 (2027-01-19)")


def test_release_not_after_last_eap(run):
    problems = run(alpha(("freeze: 2027-03-23, date: 2027-03-30", "freeze: 2027-02-22, date: 2027-03-01")))
    [p] = find(problems, "milestone-order", line=9)
    assert p.message == "Alpha IDE 2027.1 Release (2027-03-01) is not after EAP 3 (2027-03-02)."
    assert "skip EAP 3" in p.hint


RCS = ("    release:", "    rcs:\n"
                       "      - {n: 1, freeze: 2027-03-12, date: 2027-03-16}\n"
                       "      - {n: 2, freeze: 2027-03-19, date: 2027-03-23}\n"
                       "    release:")
#  with RCS: line 10/11: RC 1/2;  12: release


def test_rcs_between_last_eap_and_release_are_clean(run):
    assert run(alpha(RCS)) == []


def test_rc_not_after_last_eap(run):
    problems = run(alpha(RCS, ("freeze: 2027-03-12, date: 2027-03-16", "freeze: 2027-02-24, date: 2027-02-26")))
    [p] = find(problems, "milestone-order", line=10)
    assert p.message == "Alpha IDE 2027.1 RC 1 (2027-02-26) is not after EAP 3 (2027-03-02)."
    assert "RCs come after all EAPs" in p.hint


def test_release_not_after_last_rc(run):
    problems = run(alpha(RCS, ("freeze: 2027-03-23, date: 2027-03-30", "freeze: 2027-03-15, date: 2027-03-22")))
    [p] = find(problems, "milestone-order", line=12)
    assert p.message == "Alpha IDE 2027.1 Release (2027-03-22) is not after RC 2 (2027-03-23)."
    assert "skip RC 2" in p.hint


def test_rc_gap_explains_the_skip_rule(run):
    problems = run(alpha(RCS, ("{n: 2, freeze: 2027-03-19", "{n: 3, freeze: 2027-03-19")))
    [p] = find(problems, "rc-numbering", line=11)
    assert p.message == "Alpha IDE 2027.1: RC numbers jump from 1 to 3."
    assert "To skip an RC" in p.hint


UPDATE = """
  - version: "2027.1.1"
    rcs:
      - {n: 1, freeze: 2027-04-09, date: 2027-04-13}
    release: {freeze: 2027-04-13, date: 2027-04-20}
"""
#  appended to ALPHA (+ NEXT): - version "2027.1.1", then RC 1, release


def test_update_after_its_major_version_is_clean(run):
    assert run(alpha(extra=UPDATE)) == []


def test_update_of_older_version_may_follow_a_newer_major_version(run):
    late = UPDATE.replace("freeze: 2027-04-09, date: 2027-04-13", "freeze: 2027-07-26, date: 2027-07-28") \
                 .replace("freeze: 2027-04-13, date: 2027-04-20", "freeze: 2027-07-27, date: 2027-08-03")
    assert run(alpha(extra=NEXT + late)) == []      # 2027.1.1 ships after 2027.2


def test_update_before_its_major_version(run):
    early = UPDATE.replace("freeze: 2027-04-09, date: 2027-04-13", "freeze: 2027-03-09, date: 2027-03-11") \
                  .replace("freeze: 2027-04-13, date: 2027-04-20", "freeze: 2027-03-15, date: 2027-03-18")
    [p] = find(run(alpha(extra=early)), "version-order")
    assert p.message == "Alpha IDE 2027.1.1 is released on 2027-03-18, before 2027.1 (2027-03-30)."
    assert "after its major version" in p.hint


def test_updates_in_order(run):
    second = UPDATE.replace('"2027.1.1"', '"2027.1.2"').replace("2027-04-09, date: 2027-04-13",
                                                                "2027-04-02, date: 2027-04-06") \
                   .replace("freeze: 2027-04-13, date: 2027-04-20", "freeze: 2027-04-06, date: 2027-04-13")
    [p] = find(run(alpha(extra=UPDATE + second)), "version-order")
    assert p.message == "Alpha IDE 2027.1.2 is released on 2027-04-13, before 2027.1.1 (2027-04-20)."


def test_freeze_order_between_milestones(run):
    problems = run(alpha(("freeze: 2027-01-29, date: 2027-02-02", "freeze: 2027-01-14, date: 2027-02-02")))
    assert find(problems, "milestone-order", line=7, phrase="freeze 2027-01-14 is not after the freeze of EAP 1")


def test_weekend_freeze_is_a_warning(run):
    problems = run(alpha(("freeze: 2027-01-15", "freeze: 2027-01-17")))
    [p] = problems
    assert p.severity == "warning" and "frozen on a Sunday, 2027-01-17" in p.message


def test_warnings_do_not_count_as_errors(run):
    problems = run(CASES["weekend"][0])
    assert problems and validate.errors(problems) == []


# History: compared with the base branch.

AFTER_EAP1 = dt.date(2027, 1, 25)     # EAP 1 published, EAP 2 not yet frozen


def test_history_unchanged_is_clean(run):
    assert run(alpha(), base=alpha(), today=AFTER_EAP1) == []


def test_history_published_milestone_removed(run):
    head = alpha(("      - {n: 1, freeze: 2027-01-15, date: 2027-01-19}\n", ""))
    problems = run(head, base=alpha(), today=AFTER_EAP1)
    [p] = find(problems, "history")
    assert p.message == "Alpha IDE 2027.1 EAP 1, published on 2027-01-19, was removed."
    assert "Restore the entry" in p.hint


def test_history_removing_published_eap_and_renumbering_is_a_change(run):
    # Keys are by number, so "delete EAP 1, renumber the rest" rewrites the published EAP 1.
    head = alpha(("      - {n: 1, freeze: 2027-01-15, date: 2027-01-19}\n", ""),
                 ("{n: 2,", "{n: 1,"), ("{n: 3,", "{n: 2,"))
    problems = run(head, base=alpha(), today=AFTER_EAP1)
    [p] = find(problems, "history")
    assert "EAP 1, published on 2027-01-19, had its dates changed" in p.message


def test_history_published_milestone_changed(run):
    problems = run(alpha(("freeze: 2027-01-15, date: 2027-01-19", "freeze: 2027-01-15, date: 2027-01-20")),
                   base=alpha(), today=AFTER_EAP1)
    [p] = find(problems, "history", line=6)
    assert "published on 2027-01-19, had its dates changed" in p.message
    assert "date 2027-01-19 -> 2027-01-20" in p.message


def test_history_new_milestone_in_the_past(run):
    old = '\n  - version: "2026.3"\n    release: {freeze: 2026-12-01, date: 2026-12-08}\n'
    head = {"alpha.yaml": ALPHA.replace("versions:\n", "versions:" + old)}
    problems = run(head, base=alpha(), today=AFTER_EAP1)
    [p] = find(problems, "history")
    assert p.message == "Alpha IDE 2026.3 Release is dated 2026-12-08, which is in the past (today is 2027-01-25)."


def test_history_moving_a_future_milestone_into_the_past(run):
    problems = run(alpha(("freeze: 2027-01-29, date: 2027-02-02", "freeze: 2027-01-20, date: 2027-01-22")),
                   base=alpha(), today=AFTER_EAP1)
    assert find(problems, "history", line=7, phrase="in the past")


def test_history_future_change_is_allowed(run):
    head = alpha(("freeze: 2027-02-26, date: 2027-03-02", "freeze: 2027-03-04, date: 2027-03-09"))
    assert run(head, base=alpha(), today=AFTER_EAP1) == []


def test_history_skip_eap_after_its_freeze_is_allowed(run):
    # EAP 2 was frozen on 01-29 but not published (02-02); it is skipped on 01-30.
    head = alpha(("{n: 2, freeze: 2027-01-29, date: 2027-02-02}", "{n: 2, freeze: 2027-02-26, date: 2027-03-02}"),
                 ("      - {n: 3, freeze: 2027-02-26, date: 2027-03-02}\n", ""))
    assert run(head, base=alpha(), today=dt.date(2027, 1, 30)) == []


def test_history_not_checked_without_base(run):
    # First import: the base branch has no schedule/ yet, so the CLI passes no base.
    assert run(alpha(), today=dt.date(2027, 6, 1)) == []


# Product names, compared with the base branch.

def test_product_name_typo_is_an_error(run):
    problems = run(alpha(("name: Alpha IDE", "name: Alph IDE")), base=alpha())
    [p] = problems
    assert (p.rule, p.line, p.severity) == ("product-name", 2, "error")
    assert p.message == "product name changed from 'Alpha IDE' to 'Alph IDE'."
    assert "retitles all 4 of its events" in p.hint and "renamed_from: Alpha IDE" in p.hint


def test_product_rename_confirmed_with_renamed_from(run):
    head = alpha(("name: Alpha IDE\n", "name: Alpha Studio\nrenamed_from: Alpha IDE\n"))
    assert run(head, base=alpha()) == []


def test_renamed_from_must_name_the_old_name(run):
    head = alpha(("name: Alpha IDE\n", "name: Alpha Studio\nrenamed_from: Alpha\n"))
    [p] = run(head, base=alpha())
    assert p.message == "product name changed from 'Alpha IDE' to 'Alpha Studio', but renamed_from says 'Alpha'."


def test_renamed_from_left_in_after_the_rename_is_harmless(run):
    renamed = alpha(("name: Alpha IDE\n", "name: Alpha Studio\nrenamed_from: Alpha IDE\n"))
    assert run(renamed, base=renamed) == []


def test_product_name_not_checked_for_a_new_product_or_without_base(run):
    assert run(alpha(), base={"beta.yaml": ALPHA.replace("product: alpha", "product: beta")}) == []
    assert run(alpha(("name: Alpha IDE", "name: Alph IDE"))) == []


# The FAQ cases, applied to the converted sample.

SAMPLE_ALPHA = (CONVERTED / "alpha.yaml").read_text(encoding="utf-8")
EAP2 = "      - {n: 2, freeze: 2027-01-29, date: 2027-02-02}\n"
EAP3 = "      - {n: 3, freeze: 2027-02-26, date: 2027-03-02}\n"


def faq(run, text):
    beta = (CONVERTED / "beta.yaml").read_text(encoding="utf-8")
    return run({"alpha.yaml": text, "beta.yaml": beta}, base={"alpha.yaml": SAMPLE_ALPHA, "beta.yaml": beta})


def test_faq_sample_alpha_has_the_lines_we_edit():
    assert EAP2 in SAMPLE_ALPHA and EAP3 in SAMPLE_ALPHA


def test_faq_skip_middle_eap_by_moving_dates(run):
    text = SAMPLE_ALPHA.replace(EAP2, "      - {n: 2, freeze: 2027-02-26, date: 2027-03-02}\n").replace(EAP3, "")
    assert faq(run, text) == []


def test_faq_skip_last_eap_by_deleting_it(run):
    assert faq(run, SAMPLE_ALPHA.replace(EAP3, "")) == []


def test_faq_deleting_a_middle_eap_is_rejected(run):
    problems = faq(run, SAMPLE_ALPHA.replace(EAP2, ""))
    [p] = errors(problems)
    assert p.rule == "eap-numbering" and p.message == "Alpha IDE 2027.1: EAP numbers jump from 1 to 3."
    assert "To skip an EAP, give it the dates of the next one" in p.hint


# The command line, as TeamCity runs it.

def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                   capture_output=True)


def test_cli_compares_with_the_base_ref(tmp_path, monkeypatch, capsys):
    git(tmp_path, "init", "-q", "-b", "main")
    write(tmp_path / "schedule", alpha())
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base")
    write(tmp_path / "schedule", alpha(("date: 2027-01-19", "date: 2027-01-20")))
    monkeypatch.chdir(tmp_path)

    assert validate.main(["--base-ref", "main", "--today", "2027-01-25"]) == 1
    out = capsys.readouterr().out
    assert "schedule/alpha.yaml:6: error: Alpha IDE 2027.1 EAP 1, published on 2027-01-19, had its dates changed" in out
    assert out.rstrip().endswith("1 product(s), 4 milestone(s): 1 error(s), 0 warning(s).")


def test_cli_skips_history_when_base_has_no_schedule(tmp_path, monkeypatch, capsys):
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "empty")
    write(tmp_path / "schedule", alpha())
    monkeypatch.chdir(tmp_path)

    assert validate.main(["--base-ref", "main", "--today", "2027-06-01"]) == 0
    assert "main has no schedule/, so the history and product-name checks are skipped" in capsys.readouterr().out


def test_cli_teamcity_reports_one_test_per_rule(tmp_path, monkeypatch, capsys):
    write(tmp_path / "schedule", alpha(("{n: 3,", "{n: 4,")))
    monkeypatch.chdir(tmp_path)

    assert validate.main(["--teamcity"]) == 1
    out = capsys.readouterr().out
    assert out.count("##teamcity[testStarted") == len(validate.RULES)
    [failed] = [l for l in out.splitlines() if l.startswith("##teamcity[testFailed")]
    assert "name='eap-numbering: EAP numbers run 1..N" in failed
    assert "details='schedule/alpha.yaml:8: error: Alpha IDE 2027.1: EAP numbers jump from 2 to 4.|n" in failed
