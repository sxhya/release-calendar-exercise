"""Put the messy pre-cutover state into the test calendar.

    .venv/bin/python demo/2_seed_calendar.py [--yes]

Deletes every event in the test calendar and loads the 15 events of sample/calendar-export.ics,
with their original UIDs. Run it again at any time to start over; it is also the rollback for
the cutover rehearsal (demo/3_cutover.py).
"""
from __future__ import annotations

import argparse
import subprocess
import sys

from common import ROOT, calendar_config, confirm, fail, step

ICS = "sample/calendar-export.ics"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    a = ap.parse_args()
    key, calendar = calendar_config()

    from release_calendar.gcal import GoogleCalendar
    cal = GoogleCalendar.connect(calendar, key)
    events = cal.list_events()
    step(f"Calendar {cal.label}: {len(events)} event(s) now")
    if not confirm(f"Delete them all and load the 15 events of {ICS}?", a.yes):
        return 1
    if subprocess.run([sys.executable, "dev/seed_test_calendar.py", key, calendar, ICS, "--wipe"], cwd=ROOT).returncode:
        fail("Seeding failed (see above).")

    step("What the first sync would do now (dry run)")
    return subprocess.run([sys.executable, "-m", "release_calendar.sync", "--adopt", "sample/adoption.yaml"],
                          cwd=ROOT).returncode


if __name__ == "__main__":
    sys.exit(main())
