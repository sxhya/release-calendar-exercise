"""Test the merge gate with three pull requests: two wrong schedule changes and one correct.

    .venv/bin/python demo/4_test_merge_gate.py [--keep]

Each change is made on top of origin/main in a temporary worktree (your checkout is not touched),
pushed as a demo/gate-* branch and opened as a pull request. Then the script waits for TeamCity's
"Validate" check and compares the result with what is expected:

  wrong: delete a middle EAP        → red, only the eap-numbering rule fails, merge blocked
  wrong: release before last EAP    → red, only the milestone-order rule fails, merge blocked
  right: skip an EAP as the FAQ says → green, merge allowed

Nothing is merged. The pull requests are closed and their branches deleted at the end, unless --keep.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from common import (STATUS_CONTEXT, VALIDATE, TeamCity, fail, gh_api, repo_slug, require_gh, run, step)

ALPHA = "schedule/alpha.yaml"
EAP2 = "{n: 2, freeze: 2027-01-29, date: 2027-02-02}"
EAP3 = "{n: 3, freeze: 2027-02-26, date: 2027-03-02}"


@dataclass
class Case:
    branch: str
    title: str
    replacements: list[tuple[str, str]]   # applied to schedule/alpha.yaml
    expect: str                           # "success" or "failure"
    rule: str | None = None               # the only TeamCity test expected to fail
    pr: int = 0
    sha: str = ""


CASES = [
    Case("demo/gate-eap-gap", "Demo: skip Alpha 2027.1 EAP 2 by deleting it (expected to fail)",
         [(f"      - {EAP2}\n", "")], "failure", "eap-numbering"),
    Case("demo/gate-release-before-eap", "Demo: move the Alpha 2027.1 release before EAP 3 (expected to fail)",
         [("      freeze: 2027-03-23\n      date: 2027-03-30\n", "      freeze: 2027-02-22\n      date: 2027-02-26\n")],
         "failure", "milestone-order"),
    Case("demo/gate-correct-skip", "Demo: skip Alpha 2027.1 EAP 2 as the FAQ says (expected to pass)",
         [(EAP2, EAP3.replace("n: 3", "n: 2")), (f"      - {EAP3}\n", "")], "success"),
]


def open_pr(case: Case, worktree: Path, slug: str) -> None:
    git = lambda *a: run("git", *a, cwd=worktree)   # noqa: E731
    git("checkout", "-q", "-B", case.branch, "origin/main")
    path = worktree / ALPHA
    text = path.read_text()
    for old, new in case.replacements:
        if old not in text:
            fail(f"{ALPHA} on main no longer contains {old.strip()!r}; adjust CASES in {Path(__file__).name}.")
        text = text.replace(old, new, 1)
    path.write_text(text)
    local = subprocess.run([sys.executable, "-m", "release_calendar.validate", "--base-ref", "origin/main"],
                           cwd=worktree, capture_output=True, text=True)
    print(f"\n{case.title}\n  local check: {local.stdout.strip().splitlines()[-1]}")
    git("commit", "-q", "-am", case.title)
    git("push", "-q", "-f", "origin", f"{case.branch}:{case.branch}")
    case.sha = git("rev-parse", "HEAD").stdout.strip()
    existing = gh_api(f"repos/{slug}/pulls?head={slug.split('/')[0]}:{case.branch}&state=open")
    if existing:
        case.pr = existing[0]["number"]
    else:
        body = "Merge gate demo, opened by demo/4_test_merge_gate.py. It will be closed without merging."
        url = run("gh", "pr", "create", "--repo", slug, "--base", "main", "--head", case.branch,
                  "--title", case.title, "--body", body).stdout.strip()
        case.pr = int(url.rstrip("/").split("/")[-1])
    print(f"  pull request #{case.pr}, commit {case.sha[:7]}")


def wait_for_status(case: Case, slug: str, timeout: int = 900) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = gh_api(f"repos/{slug}/commits/{case.sha}/status")
        state = next((s["state"] for s in status["statuses"] if s["context"] == STATUS_CONTEXT), "none")
        if state in ("success", "failure", "error"):
            return state
        time.sleep(10)
    fail(f"No result for #{case.pr} after {timeout}s. Is the TeamCity agent running?")


def merge_state(case: Case, slug: str) -> str:
    for _ in range(10):     # GitHub computes it lazily and answers UNKNOWN at first
        state = run("gh", "pr", "view", str(case.pr), "--repo", slug, "--json", "mergeStateStatus",
                    "--jq", ".mergeStateStatus").stdout.strip()
        if state != "UNKNOWN":
            return state
        time.sleep(3)
    return state


def judge(case: Case, slug: str, tc: TeamCity) -> bool:
    state = wait_for_status(case, slug)
    merge = merge_state(case, slug)
    builds = tc.builds(f"buildType:{VALIDATE},branch:(name:pull/{case.pr}),revision:{case.sha},defaultFilter:false,count:1")
    failed = tc.failed_tests(builds[0]["id"]) if builds else []
    names = [name for name, _ in failed]

    problems = []
    if state != case.expect:
        problems.append(f"check is {state}, expected {case.expect}")
    if case.expect == "failure":
        if len(names) != 1 or not names[0].startswith(f"schedule: {case.rule}:"):
            problems.append(f"expected only the {case.rule} rule to fail, got: {names or 'no failed tests'}")
        if merge != "BLOCKED":
            problems.append(f"merge state is {merge}, expected BLOCKED")
    elif merge != "CLEAN":
        problems.append(f"merge state is {merge}, expected CLEAN")

    print(f"\n#{case.pr} {case.title}")
    print(f"  {STATUS_CONTEXT}: {state}   merge: {merge}   build: {builds[0]['webUrl'] if builds else 'not found'}")
    for name, details in failed:
        print(f"  failed: {name}")
        print("\n".join(f"    {line}" for line in details.splitlines()))
    print(f"  {'AS EXPECTED' if not problems else 'UNEXPECTED: ' + '; '.join(problems)}")
    return not problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--keep", action="store_true", help="leave the pull requests open")
    a = ap.parse_args()
    require_gh()
    slug = repo_slug()
    tc = TeamCity()
    run("git", "fetch", "-q", "origin")

    step("Opening the pull requests")
    worktree = Path(tempfile.mkdtemp(prefix="merge-gate-")) / "wt"
    run("git", "worktree", "add", "-q", "--detach", str(worktree), "origin/main")
    try:
        for case in CASES:
            open_pr(case, worktree, slug)
    finally:
        run("git", "worktree", "remove", "--force", str(worktree), check=False)
        shutil.rmtree(worktree.parent, ignore_errors=True)

    step("Waiting for TeamCity (a few minutes)")
    tc.check_for_changes()
    results = [judge(case, slug, tc) for case in CASES]

    if not a.keep:
        step("Cleaning up")
        for case in CASES:
            run("gh", "pr", "close", str(case.pr), "--repo", slug, "--delete-branch", check=False)
            run("git", "branch", "-q", "-D", case.branch, check=False)
            print(f"Closed #{case.pr} and deleted {case.branch}.")

    step("Result")
    print(f"{sum(results)} of {len(results)} pull requests behaved as expected.")
    return 0 if all(results) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("\nStopped.")
