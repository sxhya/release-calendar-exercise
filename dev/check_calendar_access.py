"""Check that the service account can read and write the test calendar.

Usage: check_calendar_access.py <service-account-key.json> <calendar-id>

Creates one temporary event, reads it back, deletes it, and confirms it is gone.
"""
import sys
import datetime as dt

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

SCOPES = ["https://www.googleapis.com/auth/calendar"]
MARKER = {"private": {"release-sync-access-check": "1"}}


def hint(err: HttpError) -> str:
    text = str(err)
    if "accessNotConfigured" in text or "has not been used" in text:
        return "Google Calendar API is not enabled in the Cloud project."
    if err.resp.status == 404:
        return "Calendar not found: wrong ID, or not shared with the service account."
    if err.resp.status == 403:
        return "Calendar is shared read-only; it needs 'Make changes to events'."
    return ""


def main(key_path: str, calendar_id: str) -> int:
    creds = service_account.Credentials.from_service_account_file(key_path, scopes=SCOPES)
    api = build("calendar", "v3", credentials=creds, cache_discovery=False)
    print(f"service account: {creds.service_account_email}")

    step = "read calendar metadata"
    try:
        cal = api.calendars().get(calendarId=calendar_id).execute()
        print(f"[ok] {step}: '{cal['summary']}', time zone {cal.get('timeZone')}")

        step = "list events"
        events = api.events().list(calendarId=calendar_id, maxResults=250,
                                   singleEvents=True, showDeleted=False).execute().get("items", [])
        print(f"[ok] {step}: {len(events)} event(s)")
        for e in events[:20]:
            start = e["start"].get("date") or e["start"].get("dateTime")
            print(f"       {start}  {e.get('summary', '(no title)')}")

        step = "create a temporary event"
        day = dt.date.today() + dt.timedelta(days=1)
        body = {
            "summary": "release-sync access check (safe to delete)",
            "start": {"date": day.isoformat()},
            "end": {"date": (day + dt.timedelta(days=1)).isoformat()},
            "extendedProperties": MARKER,
        }
        created = api.events().insert(calendarId=calendar_id, body=body).execute()
        print(f"[ok] {step}: id {created['id']}")

        step = "read it back"
        got = api.events().get(calendarId=calendar_id, eventId=created["id"]).execute()
        assert got.get("extendedProperties") == MARKER, "extended properties not preserved"
        print(f"[ok] {step}: extended properties preserved")

        step = "delete it"
        api.events().delete(calendarId=calendar_id, eventId=created["id"]).execute()
        after = api.events().get(calendarId=calendar_id, eventId=created["id"]).execute()
        assert after.get("status") == "cancelled", f"status after delete: {after.get('status')}"
        print(f"[ok] {step}: event is gone (status 'cancelled')")
    except HttpError as err:
        print(f"[FAIL] {step}: HTTP {err.resp.status}: {err.reason}")
        if hint(err):
            print(f"       {hint(err)}")
        return 1

    print("All checks passed.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1], sys.argv[2]))
