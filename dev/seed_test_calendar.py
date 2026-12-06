"""Load a calendar export (.ics) into a test Google Calendar.

Usage: seed_test_calendar.py <key.json> <calendar-id> <export.ics> [--wipe]

Refuses to touch a calendar that already has events. --wipe deletes them first,
but only in a calendar whose name contains "test". Events keep their UIDs, so
re-seeding gives the same calendar again.
"""
import argparse
import datetime as dt
import sys

import icalendar
from google.oauth2 import service_account
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/calendar"]


def list_events(api, calendar_id):
    events, token = [], None
    while True:
        page = api.events().list(calendarId=calendar_id, singleEvents=False, showDeleted=False,
                                 maxResults=2500, pageToken=token).execute()
        events += page.get("items", [])
        token = page.get("nextPageToken")
        if not token:
            return events


def gcal_time(prop):
    value = prop.dt
    if isinstance(value, dt.datetime):
        # Recurring events need a time zone name, not just an offset.
        return {"dateTime": value.isoformat(), "timeZone": prop.params.get("TZID", "UTC")}
    return {"date": value.isoformat()}


def to_body(event):
    body = {
        "iCalUID": str(event["UID"]),
        "summary": str(event.get("SUMMARY", "")),
        "start": gcal_time(event["DTSTART"]),
        "end": gcal_time(event["DTEND"]),
        "status": "confirmed",
        "transparency": "transparent" if str(event.get("TRANSP", "")) == "TRANSPARENT" else "opaque",
    }
    for ics_name, api_name in (("DESCRIPTION", "description"), ("LOCATION", "location")):
        if str(event.get(ics_name, "")):
            body[api_name] = str(event[ics_name])
    if "RRULE" in event:
        body["recurrence"] = ["RRULE:" + event["RRULE"].to_ical().decode()]
    return body


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("key")
    parser.add_argument("calendar_id")
    parser.add_argument("ics")
    parser.add_argument("--wipe", action="store_true", help="delete existing events first (test calendars only)")
    args = parser.parse_args()

    with open(args.ics, "rb") as f:
        events = list(icalendar.Calendar.from_ical(f.read()).walk("VEVENT"))
    creds = service_account.Credentials.from_service_account_file(args.key, scopes=SCOPES)
    api = build("calendar", "v3", credentials=creds, cache_discovery=False)
    name = api.calendars().get(calendarId=args.calendar_id).execute()["summary"]

    existing = list_events(api, args.calendar_id)
    if existing:
        if not args.wipe:
            sys.exit(f"'{name}' already has {len(existing)} event(s). Re-run with --wipe to replace them.")
        if "test" not in name.lower():
            sys.exit(f"Refusing to wipe '{name}': --wipe only works on calendars whose name contains 'test'.")
        for e in existing:
            api.events().delete(calendarId=args.calendar_id, eventId=e["id"]).execute()
        print(f"deleted {len(existing)} event(s)")

    for event in events:
        body = to_body(event)
        api.events().import_(calendarId=args.calendar_id, body=body).execute()
        print(f"imported  {body['start'].get('date') or body['start']['dateTime'][:16]:16}  {body['summary']}")
    return 0 if len(list_events(api, args.calendar_id)) == len(events) else 1


if __name__ == "__main__":
    sys.exit(main())
