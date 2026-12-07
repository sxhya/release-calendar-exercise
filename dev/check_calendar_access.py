"""Check that a service account can read and write a calendar.

Usage: check_calendar_access.py <key.json> <calendar-id>

Creates a temporary event, reads it back and deletes it.
"""
import datetime as dt
import sys
from pathlib import Path

from googleapiclient.errors import HttpError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from release_calendar.gcal import GoogleCalendar, credentials  # noqa: E402

MARKER = {"private": {"release-sync-access-check": "1"}}


def hint(err: HttpError) -> str:
    if "accessNotConfigured" in str(err) or "has not been used" in str(err):
        return "The Google Calendar API is not enabled in the Cloud project."
    if err.resp.status == 404:
        return "Calendar not found: wrong ID, or not shared with the service account."
    if err.resp.status == 403:
        return "The calendar is shared read-only; it needs 'Make changes to events'."
    return ""


def main(key_path: str, calendar_id: str) -> int:
    creds = credentials(key_path)
    print(f"service account: {creds.service_account_email}")
    step = "read the calendar"
    try:
        cal = GoogleCalendar.connect(calendar_id, creds=creds)
        print(f"ok   {step}: {cal.label}, time zone {cal.info.get('timeZone')}")

        step = "create an event"
        day = dt.date.today() + dt.timedelta(days=1)
        body = {"summary": "release-sync access check (safe to delete)",
                "start": {"date": day.isoformat()},
                "end": {"date": (day + dt.timedelta(days=1)).isoformat()},
                "extendedProperties": MARKER}
        created = cal.insert(body)
        print(f"ok   {step}")

        step = "read it back"
        got = cal.api.events().get(calendarId=calendar_id, eventId=created["id"]).execute()
        assert got.get("extendedProperties") == MARKER, "private properties were not kept"
        print(f"ok   {step}, private properties kept")

        step = "delete it"
        cal.delete(created["id"])
        print(f"ok   {step}")
    except HttpError as err:
        print(f"FAIL {step}: HTTP {err.resp.status} {err.reason}. {hint(err)}")
        return 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1], sys.argv[2]))
