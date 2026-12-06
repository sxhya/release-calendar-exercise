# 0. Sandbox

The test environment: a TeamCity server, a test Google Calendar, and a messy sample export.

## TeamCity

`teamcity/docker-compose.yml` runs TeamCity 2026.2.3: a server and one Linux agent. The agent has Python 3.12 and git, so builds don't need Docker. The stack needs about 16 GB of disk.

```sh
cd teamcity && mkdir -p data/server data/agent-conf logs/server && docker compose up -d
```

These steps are done by hand once in the UI at http://localhost:8111:

1. Run the first-start wizard: keep the internal database, accept the license and create an admin account.
2. Authorize the agent: **Agents → Unauthorized → agent-1**.
3. Create two tokens and store them in `~/.config/release-sync/`, never in the repository:
   - **A TeamCity access token**, for scripted setup through the REST API.
   - **A fine-grained GitHub token**, limited to this repository. It needs *Contents* and *Pull requests* read-only, and *Commit statuses* read and write.

The project itself is defined in `.teamcity/settings.kts` (Part 2).

## Test calendar

The test calendar is shared with a Google service account, which can "Make changes to events". The account's key is stored in `~/.config/release-sync/`. This checks access:

```sh
python dev/check_calendar_access.py <key.json> <calendar-id>
```

It reads the calendar, then creates, reads back and deletes an event. On the way it confirms that private extended properties survive a round trip. The sync relies on them to recognize its own events.

## Sample export

`sample/calendar-export.ics` is a hand-edited release calendar for two fictional products, Alpha IDE and Beta Studio. It has 15 events from November 2026 to April 2027 and contains the three problems the task asks for:

| Problem | Event |
|---|---|
| Skipped EAP | `SKIPPED: Alpha IDE 2027.1 EAP 3`. The next EAP is still called "EAP 4". |
| Version typo | `Beta Studio 2072.1 EAP 2`, which should be 2027.1. |
| Release conflict | Two `Alpha IDE 2026.3 Release` events on 2026-12-08. The second one was copied for Beta Studio and never renamed: its description says "Beta Studio 2026.3 GA". |

The export also contains everyday mess:
- **Inconsistent titles:** `Alpha 2027.1 EAP2`, `[Beta Studio] 2027.1 EAP #1`, `beta studio 2027.1 eap 4`, `… – Release`.
- **A timed event** where every other milestone is all-day.
- **Three events that aren't milestones:**
  - a weekly recurring "Release sync" meeting;
  - a retro;
  - "Office closed".

To load the export into the test calendar (`--wipe` only works on calendars whose name contains "test"):

```sh
python dev/seed_test_calendar.py <key.json> <calendar-id> sample/calendar-export.ics --wipe
```
