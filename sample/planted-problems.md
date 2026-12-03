# Sample calendar: what's planted in it

[`calendar-export.ics`](calendar-export.ics) imitates a Google Calendar export of a hand-edited "Release schedule" calendar. It has 15 events for two fictional products, **Alpha IDE** and **Beta Studio**, from November 2026 to April 2027. The same events are loaded into the test Google Calendar by `dev/seed_test_calendar.py`.

The file contains the three problems the task asks for, plus the ordinary mess a hand-edited calendar collects. This document is the answer key: it says what the converter, the validator and the sync are expected to do with every event.

## The three planted problems

### 1. Skipped EAP: Alpha IDE 2027.1 EAP 3

- **Event:** `SKIPPED: Alpha IDE 2027.1 EAP 3`, 2027-02-16.
- **What happened:** the EAP was cancelled. Someone renamed the event instead of deleting it, and the next one is still called "EAP 4" (2027-03-02).
- **The trap:**
  - A converter that only looks for "EAP 3" in the title keeps it as a real EAP.
  - A converter that drops it without renumbering leaves the numbers 1, 2, 4.
- **Expected:**
  - The converter recognizes the `SKIPPED` marker and lists the event in its report.
  - Under the skip rule (decision D5), EAP 3 takes EAP 4's date, 2027-03-02, and EAP 4 disappears.
  - If the numbers are kept as they are, the validator fails with "Alpha IDE 2027.1: EAP numbers jump from 2 to 4".

### 2. Version typo: Beta Studio "2072.1" EAP 2

- **Event:** `Beta Studio 2072.1 EAP 2`, 2027-02-04. The digits of 2027 are transposed.
- **The trap:** one typo causes three symptoms:
  - A phantom version 2072.1 whose only milestone is EAP 2.
  - That version has no EAP 1.
  - The real 2027.1 has EAPs 1, 3, 4, with a gap at 2.
- **Expected:**
  - The validator reports the root cause first, for example: "Beta Studio 2072.1 EAP 2 is dated 2027-02-04, far from version year 2072. Did you mean 2027.1? It has EAPs 1, 3, 4."
  - The fix is recorded in `conversion-fixes.yaml` as 2072.1 → 2027.1.

### 3. Release conflict: two "Alpha IDE 2026.3 Release" events on 2026-12-08

- **Events:** two all-day events with identical titles on the same day.
  - The first, created in June, is Alpha's.
  - The second was created in September by copying Alpha's event for **Beta Studio's** release, and nobody renamed it. Its description still says "Beta Studio 2026.3 GA" and links to Beta's release notes.
- **The trap:** a converter that quietly merges identical events loses Beta's release entirely.
- **Expected:**
  - The converter keeps both events and reports the clash.
  - The validator fails with "Alpha IDE 2026.3 is released twice on 2026-12-08". This covers both readings of decision D6: the same version twice, and the same product twice on one day.
  - The fix reassigns the second event to Beta Studio 2026.3.
  - Only a person can work this out from the description. That's why conversion fixes are reviewed rather than guessed.

## Mess the converter must handle (not errors)

| Event | What's messy | Read as |
| --- | --- | --- |
| `Alpha 2027.1 EAP2` | Short product name, no space before the number | Alpha IDE 2027.1 EAP 2 |
| `[Beta Studio] 2027.1 EAP #1` | Brackets and `#`; a timed 10:00–10:30 event instead of all-day | Beta Studio 2027.1 EAP 1, on that date |
| `beta studio 2027.1 eap 4` | Lower case | Beta Studio 2027.1 EAP 4 |
| `Beta Studio 2027.1 – Release` | En dash | Beta Studio 2027.1 Release |
| *(all events)* | No freeze dates anywhere | Filled in by a convention (decision D4) and flagged for the owners to confirm |

## Events that aren't milestones

These aren't in the config, so the sync will delete them. The cutover announcement has to warn their owners first.

| Event | What it is | Expected |
| --- | --- | --- |
| `Release sync` | Weekly meeting on Mondays, Nov 2026 – Apr 2027 (recurring, 25 occurrences) | Deleted as a whole series, not occurrence by occurrence |
| `Alpha IDE 2026.3 retro` | Meeting on 2026-12-17 | Its title contains a product and a version, but it isn't a milestone; the converter must not read it as one |
| `Office closed` | Dec 24 – Jan 1, multi-day | Deleted; belongs in a team calendar |

## Expected schedule after conversion and fixes

Freeze dates follow the recommendation in D4: 2 working days before an EAP, 5 before a release. Working days are Monday to Friday, and holidays are ignored (D7).

| Product | Version | Milestone | Freeze | Date | Comes from |
| --- | --- | --- | --- | --- | --- |
| Alpha IDE | 2026.3 | Release | 2026-12-01 | 2026-12-08 | first `Alpha IDE 2026.3 Release` |
| Beta Studio | 2026.3 | Release | 2026-12-01 | 2026-12-08 | second `Alpha IDE 2026.3 Release` (problem 3) |
| Alpha IDE | 2027.1 | EAP 1 | 2027-01-15 | 2027-01-19 | |
| Alpha IDE | 2027.1 | EAP 2 | 2027-01-29 | 2027-02-02 | `Alpha 2027.1 EAP2` |
| Alpha IDE | 2027.1 | EAP 3 | 2027-02-26 | 2027-03-02 | `Alpha IDE 2027.1 EAP 4` (problem 1) |
| Alpha IDE | 2027.1 | Release | 2027-03-23 | 2027-03-30 | |
| Beta Studio | 2027.1 | EAP 1 | 2027-01-19 | 2027-01-21 | `[Beta Studio] 2027.1 EAP #1` |
| Beta Studio | 2027.1 | EAP 2 | 2027-02-02 | 2027-02-04 | `Beta Studio 2072.1 EAP 2` (problem 2) |
| Beta Studio | 2027.1 | EAP 3 | 2027-02-16 | 2027-02-18 | |
| Beta Studio | 2027.1 | EAP 4 | 2027-03-02 | 2027-03-04 | `beta studio 2027.1 eap 4` |
| Beta Studio | 2027.1 | Release | 2027-04-01 | 2027-04-08 | `Beta Studio 2027.1 – Release` |

That makes 11 milestones from 15 events: 3 events aren't milestones, and 1 is the skipped EAP.

**Not planted, but worth knowing:** Alpha IDE 2027.1 is released on 2027-03-30, the day after Easter Monday. Its 5-working-day freeze window crosses Good Friday (03-26) and Easter Monday (03-29), both public holidays in Germany. If holidays were counted, the freeze would move from 03-23 to 03-19. This is a real-world case for decision D7.

## What the first sync should do

If the sync only recognizes events that carry its own key, it sees all 15 as unknown: it would delete all 15 and create 11 new ones. Subscribers would see every event disappear and reappear, and links to existing events would break. The deletion limit from D10 would rightly stop that run.

Instead, the conversion records which source event each milestone came from (the *Comes from* column), and the first sync **adopts** those events. It writes its key into them and normalizes their title, date and description. Against the seeded test calendar, the first sync should then do this:

- **0 creates.**
- **11 updates:**
  - Every milestone gets its key and a description that includes the freeze date.
  - Titles are normalized; the second `Alpha IDE 2026.3 Release` becomes `Beta Studio 2026.3 Release`, and `Alpha IDE 2027.1 EAP 4` becomes `EAP 3`.
- **4 deletes:** `Release sync` (the whole series), `Alpha IDE 2026.3 retro`, `Office closed` and `SKIPPED: Alpha IDE 2027.1 EAP 3`.

A second run must then do nothing.

## Resetting the test calendar

```sh
.venv/bin/python -I dev/seed_test_calendar.py <key.json> <calendar-id> sample/calendar-export.ics --wipe
```

`--wipe` deletes every event first and only works on a calendar whose name contains "test".
