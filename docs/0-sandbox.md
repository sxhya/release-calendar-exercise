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

`sample/calendar-export.ics` is a hand-edited release calendar for two fictional products, Alpha IDE and Beta Studio. It has 24 events from November 2026 to April 2027: EAPs, release candidates (RCs) and releases of the 2026.3 and 2027.1 versions and of their updates (2026.3.1, 2027.1.1). It contains the three problems the task asks for:

| Problem | Event |
|---|---|
| Skipped EAP | `SKIPPED: Alpha IDE 2027.1 EAP 3`. The next EAP is still called "EAP 4". |
| Version typo | `Beta Studio 2072.1 EAP 2`, which should be 2027.1. |
| Release conflict | Two `Alpha IDE 2026.3 Release` events on 2026-12-08. The second one was copied for Beta Studio and never renamed: its description says "Beta Studio 2026.3 GA". |

The export also contains everyday mess:
- **Inconsistent titles:** `Alpha 2027.1 EAP2`, `[Beta Studio] 2027.1 EAP #1`, `beta studio 2027.1 eap 4`, `Alpha IDE 2027.1 RC #2`, `beta studio 2027.1 release candidate 2`, `… – Release`.
- **A timed event** where every other milestone is all-day.
- **Three events that aren't milestones:**
  - a weekly recurring "Release sync" meeting;
  - a retro;
  - "Office closed".

To load the export into the test calendar (`--wipe` only works on calendars whose name contains "test"):

```sh
python dev/seed_test_calendar.py <key.json> <calendar-id> sample/calendar-export.ics --wipe
```

## A messier export

`sample/messy/calendar-export.ics` has 42 events. It contains every event of the sample export, so the same two reviewed fixes apply (`sample/messy/conversion-fixes.yaml`). It adds a third product, Gamma Designer, and problems that the newer checks catch: RCs, update versions and the version format. After conversion, the validator reports these eight errors and no warnings:

| Rule | Planted problem |
|---|---|
| `rc-numbering` | `Alpha IDE 2026.3.1 RC 3` was added as a respin, but there's no RC 2. |
| `rc-numbering` | `Beta Studio 2027.1 RC2` was moved to Mar 30 by copying it, and the Mar 25 event was never deleted. |
| `version-order` | `Alpha IDE 2026.3.2 Release` (Jan 14) comes before 2026.3.1 (Jan 21). |
| `version-order` | `Beta Studio 2027.1.1 – Release` (Mar 31) comes before 2027.1 itself (Apr 8). |
| `milestone-order` | `Alpha IDE 2027.1.1 RC2` (Apr 22) comes after the 2027.1.1 release (Apr 20). |
| `milestone-order` | `Gamma Designer 2027.1 Release Candidate 1` (Feb 16) comes before `[GD] 2027.1 EAP 2` (Feb 23). |
| `version-format` | `Gamma Designer 2026.4.0 Release`: a major version is written `2026.4`. |
| `release-conflict` | Gamma Designer 2026.4.1 and 2027.1 are both released on Apr 15. |

It also has mess that the converter has to handle, and that the validator must accept:

- **More title variants:** `GAMMA 2027.1 — EAP 1`, `[GD] 2027.1 RC 3`, `alpha ide 2026.3.3 release`, `Gamma 2026.4.1 release`, and a misspelled product, `Beta Stuido 2026.3.1 RC1`. The misspelling is listed as an alias in the conversion config. Without the alias, the event wouldn't be recognized, and the sync would delete it.
- **A skipped RC:** `SKIPPED – Gamma 2027.1 RC 2`. By the skip rule, RC 3 becomes RC 2.
- **A timed RC:** `[GD] 2027.1 RC 3` at 15:00.
- **An update after a newer major version:** Alpha IDE 2026.3.3 ships on Apr 6, after 2027.1. That's allowed.
- **Branches and repositories written by hand** in descriptions, which the converter reads (see [Part 1](1-schedule.md#converting-the-sample-calendar)). Alpha 2027.1.1 states its own branch, `release/2027.1.x`, instead of the conventional one. Two Beta 2027.1 events disagree, `271` against `271-stable`. A Gamma event names a repository other than the configured one. The original sample also has two such lines, both matching the conventions.
- **More events that aren't milestones:** a weekly "Release notes review", a "Gamma Designer 2027.1 kickoff", and a three-day "Alpha IDE 2027.1 bug bash".

```sh
python -m release_calendar.convert sample/messy/calendar-export.ics --fixes sample/messy/conversion-fixes.yaml --out /tmp/messy
python -m release_calendar.validate --schedule /tmp/messy
```
