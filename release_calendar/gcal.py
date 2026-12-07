"""The four Google Calendar operations the sync needs: list, insert, replace and delete."""
from __future__ import annotations

import json
import os
from pathlib import Path

SCOPES = ["https://www.googleapis.com/auth/calendar"]


def credentials(key_path: str | None = None):
    """The service-account key from key_path, $RELEASE_SYNC_KEY_FILE, or $RELEASE_SYNC_KEY_JSON (the key itself,
    as TeamCity passes it)."""
    from google.oauth2 import service_account

    path = key_path or os.environ.get("RELEASE_SYNC_KEY_FILE")
    if path:
        return service_account.Credentials.from_service_account_file(str(Path(path).expanduser()), scopes=SCOPES)
    if os.environ.get("RELEASE_SYNC_KEY_JSON"):
        return service_account.Credentials.from_service_account_info(
            json.loads(os.environ["RELEASE_SYNC_KEY_JSON"]), scopes=SCOPES)
    raise SystemExit("No service-account key: pass --key, or set RELEASE_SYNC_KEY_FILE or RELEASE_SYNC_KEY_JSON.")


class GoogleCalendar:
    def __init__(self, api, calendar_id: str, info: dict):
        self.api, self.calendar_id, self.info = api, calendar_id, info   # info: the calendar resource
        self.label = f"'{info.get('summary', calendar_id)}'"

    @classmethod
    def connect(cls, calendar_id: str, key_path: str | None = None, creds=None) -> GoogleCalendar:
        """Connects with creds if given, else with credentials(key_path)."""
        from googleapiclient.discovery import build

        api = build("calendar", "v3", credentials=creds or credentials(key_path), cache_discovery=False)
        return cls(api, calendar_id, api.calendars().get(calendarId=calendar_id).execute(num_retries=3))

    def list_events(self) -> list[dict]:
        # singleEvents=False returns a recurring series as one item, so it is deleted as a whole.
        events, token = [], None
        while True:
            page = self.api.events().list(calendarId=self.calendar_id, singleEvents=False, showDeleted=False,
                                          maxResults=2500, pageToken=token).execute(num_retries=3)
            events += page.get("items", [])
            token = page.get("nextPageToken")
            if not token:
                return events

    def insert(self, body: dict) -> dict:
        return self.api.events().insert(calendarId=self.calendar_id, body=body).execute(num_retries=3)

    def update(self, event_id: str, body: dict) -> dict:
        # A full replace: fields the sync doesn't set, such as a location, are cleared.
        return self.api.events().update(calendarId=self.calendar_id, eventId=event_id, body=body).execute(num_retries=3)

    def delete(self, event_id: str) -> None:
        from googleapiclient.errors import HttpError
        try:
            self.api.events().delete(calendarId=self.calendar_id, eventId=event_id).execute(num_retries=3)
        except HttpError as e:
            if e.resp.status != 410:   # already deleted
                raise
