"""Thin Google Calendar client, plus an in-memory fake with the same interface for tests.

The sync only needs four operations: list every event, insert, replace (full PUT, so
fields we don't set, such as a location or a timed start, are cleared) and delete.
"""
from __future__ import annotations

import copy
import itertools
import json
import os
from pathlib import Path
from typing import Protocol

SCOPES = ["https://www.googleapis.com/auth/calendar"]


class Calendar(Protocol):
    label: str

    def list_events(self) -> list[dict]: ...
    def insert(self, body: dict) -> dict: ...
    def update(self, event_id: str, body: dict) -> dict: ...
    def delete(self, event_id: str) -> None: ...


class GoogleCalendar:
    def __init__(self, api, calendar_id: str, label: str):
        self.api, self.calendar_id, self.label = api, calendar_id, label

    @classmethod
    def connect(cls, calendar_id: str, key_path: str | None = None) -> "GoogleCalendar":
        """Credentials: --key path, else $RELEASE_SYNC_KEY_FILE, else $RELEASE_SYNC_KEY_JSON (the key's content,
        as stored in a TeamCity password parameter)."""
        from google.oauth2 import service_account
        from googleapiclient.discovery import build

        path = key_path or os.environ.get("RELEASE_SYNC_KEY_FILE")
        if path:
            creds = service_account.Credentials.from_service_account_file(str(Path(path).expanduser()), scopes=SCOPES)
        elif os.environ.get("RELEASE_SYNC_KEY_JSON"):
            info = json.loads(os.environ["RELEASE_SYNC_KEY_JSON"])
            creds = service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
        else:
            raise SystemExit("No service-account key: pass --key, or set RELEASE_SYNC_KEY_FILE or RELEASE_SYNC_KEY_JSON.")
        api = build("calendar", "v3", credentials=creds, cache_discovery=False)
        summary = api.calendars().get(calendarId=calendar_id).execute(num_retries=3).get("summary", calendar_id)
        return cls(api, calendar_id, f"'{summary}'")

    def list_events(self) -> list[dict]:
        # singleEvents=False: a recurring series comes back as one item (its master), so it is
        # deleted as a whole. Modified occurrences come back as extra items with recurringEventId.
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
        return self.api.events().update(calendarId=self.calendar_id, eventId=event_id, body=body).execute(num_retries=3)

    def delete(self, event_id: str) -> None:
        from googleapiclient.errors import HttpError
        try:
            self.api.events().delete(calendarId=self.calendar_id, eventId=event_id).execute(num_retries=3)
        except HttpError as e:
            if e.resp.status != 410:   # 410 Gone: already deleted, which is what we want
                raise


class FakeCalendar:
    """In-memory calendar with the GoogleCalendar interface. Stores bodies as given (like a PUT)."""

    def __init__(self, label: str = "'fake'"):
        self.label = label
        self.events: dict[str, dict] = {}
        self._ids = itertools.count(1)
        self.calls: list[tuple[str, str]] = []   # (operation, event id), for assertions

    def add(self, body: dict) -> dict:
        """Seed an event as if it had been created by hand (like events.import)."""
        n = next(self._ids)
        ev = copy.deepcopy(body)
        ev["id"] = f"ev{n:04d}"
        ev.setdefault("iCalUID", f"{ev['id']}@fake")
        ev.setdefault("status", "confirmed")
        ev["created"] = f"2026-01-01T00:00:{n:02d}Z" if n < 60 else f"2026-01-01T00:{n // 60:02d}:{n % 60:02d}Z"
        self.events[ev["id"]] = ev
        return copy.deepcopy(ev)

    def list_events(self) -> list[dict]:
        return [copy.deepcopy(e) for e in self.events.values() if e.get("status") != "cancelled"]

    def insert(self, body: dict) -> dict:
        ev = self.add(body)
        self.calls.append(("insert", ev["id"]))
        return ev

    def update(self, event_id: str, body: dict) -> dict:
        old = self.events[event_id]
        ev = copy.deepcopy(body)
        for keep in ("id", "iCalUID", "created"):
            ev[keep] = old[keep]
        ev.setdefault("status", "confirmed")
        self.events[event_id] = ev
        self.calls.append(("update", event_id))
        return copy.deepcopy(ev)

    def delete(self, event_id: str) -> None:
        self.events.pop(event_id, None)
        # Deleting a series master also deletes its modified occurrences.
        for eid in [i for i, e in self.events.items() if e.get("recurringEventId") == event_id]:
            del self.events[eid]
        self.calls.append(("delete", event_id))
