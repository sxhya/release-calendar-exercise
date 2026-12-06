"""Rehearse the cutover (docs/4-cutover.md) on the test calendar.

    .venv/bin/python demo/3_cutover.py [--yes]

  1. Checks that Validate is green on main and that this checkout's schedule is main's.
  2. Backs up the calendar's events to ~/.config/release-sync/backups/.
  3. Asks you to make the calendar read-only for people (manual, in Google Calendar).
  4. Dry run with the adoption map; you confirm every line.
  5. Runs the TeamCity build "Sync calendar" with --adopt: it applies and verifies.
  6. Runs it again without options: it must find nothing to do.
  7. Prints the last manual step: turning on the triggers.

To start over, run demo/2_seed_calendar.py.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys

from common import (CONFIG, ROOT, STATUS_CONTEXT, SYNC, TeamCity, calendar_config, confirm, fail, gh_api,
                    repo_slug, require_gh, run, step, wait_for_user)

ADOPTION = "sample/adoption.yaml"


def check_main(slug: str) -> None:
    step("1. Preconditions")
    run("git", "fetch", "-q", "origin")
    sha = run("git", "rev-parse", "origin/main").stdout.strip()
    status = gh_api(f"repos/{slug}/commits/{sha}/status")
    state = next((s["state"] for s in status["statuses"] if s["context"] == STATUS_CONTEXT), "missing")
    print(f"main is {sha[:7]}; {STATUS_CONTEXT}: {state}")
    if state != "success":
        fail("Validate must be green on main before the cutover.")
    if run("git", "diff", "--quiet", "origin/main", "--", "schedule", ADOPTION, "release_calendar", check=False).returncode:
        fail("This checkout's schedule/, sample/adoption.yaml or release_calendar/ differ from origin/main.\n"
             "The dry run must use what TeamCity will sync: check out origin/main first.")
    print("This checkout matches main.")


def backup(key: str, calendar: str):
    step("2. Backup")
    from release_calendar.gcal import GoogleCalendar
    cal = GoogleCalendar.connect(calendar, key)
    events = cal.list_events()
    folder = CONFIG / "backups"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / f"calendar-{dt.datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(events, indent=1, ensure_ascii=False))
    print(f"{cal.label}: {len(events)} event(s) saved to {path}")
    print("For a real calendar, also export it in Google Calendar (Settings → Import & export) and keep the .ics.")


def sync_in_teamcity(tc: TeamCity, extra_args: str) -> list[str]:
    build_id = tc.queue(SYNC, {"sync.extra.args": extra_args})
    print(f"Queued TeamCity build {build_id} (Sync calendar{', ' + extra_args if extra_args else ''}). Waiting...")
    build = tc.wait(build_id)
    output = tc.step_output(build_id, "Sync")
    print("\n".join(f"  | {line}" for line in output))
    print(f"Build #{build['number']}: {build['status']} ({build['webUrl']})")
    if build["status"] != "SUCCESS":
        fail("The sync build failed. Nothing more is done; see the build log. To start over: demo/2_seed_calendar.py")
    return output


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--yes", action="store_true", help="don't stop for confirmations and manual steps")
    a = ap.parse_args()
    require_gh()
    slug = repo_slug()
    key, calendar = calendar_config()
    tc = TeamCity()

    check_main(slug)
    backup(key, calendar)

    step("3. Make the calendar read-only")
    if not a.yes:
        wait_for_user("In Google Calendar → the calendar's settings → Share with specific people: set everyone to\n"
                      "\"See all event details\". Only the service account keeps \"Make changes to events\".")

    step("4. Dry run")
    p = subprocess.run([sys.executable, "-m", "release_calendar.sync", "--adopt", ADOPTION], cwd=ROOT)
    if p.returncode:
        fail("The dry run refused to continue (see above).")
    if not confirm("Is every line above expected (no unexplained create or delete)? Apply it through TeamCity?", a.yes):
        return 1

    step("5. First sync in TeamCity, adopting the existing events")
    out = sync_in_teamcity(tc, f"--adopt {ADOPTION}")
    if not any("Verified: the calendar now matches the schedule." in l or "already matches" in l for l in out):
        fail("The sync did not report a verified result.")

    step("6. Second sync: nothing to do")
    out = sync_in_teamcity(tc, "")
    if not any("already matches" in l for l in out):
        fail("The second sync still found changes, so the sync is not idempotent here.")

    step("7. Last step (manual)")
    print("Turn on the two triggers of SyncCalendar in .teamcity/settings.kts (enabled = true) by pull request:\n"
          "after each green Validate on main, and nightly at 03:00. Then announce that the cutover is done.\n"
          "Rollback: pause the Sync calendar build and give people edit access again. "
          "For the test calendar: demo/2_seed_calendar.py")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("\nStopped.")
