# 3. Sync to Google Calendar

```sh
python -m release_calendar.sync [--apply] [--calendar ID] [--key key.json] [--adopt sample/adoption.yaml] [--max-deletes 5] [--backup FILE.ics]
```

The sync makes the calendar match the schedule exactly. Without `--apply` it only prints the plan. The calendar ID and key can also come from `RELEASE_SYNC_CALENDAR_ID` and `RELEASE_SYNC_KEY_FILE` / `RELEASE_SYNC_KEY_JSON`. Each event links to its product's file on GitHub; the link is built from the `origin` remote, and `--source-url` or `RELEASE_SYNC_SOURCE_URL` override it.

## How it works

1. **Desired state.** Each milestone becomes one all-day event, shown as "free":
   - the title is `Alpha IDE 2027.1 EAP 1`, `Alpha IDE 2027.1 RC 1` or `Alpha IDE 2027.1.1 Release`;
   - the description holds the freeze date, the branch the build is cut from (with a link to it on GitHub), the note, and a link to the product's file in Git:
     ```
     Build freeze: 2027-04-09 (Fri)
     Branch: release/2027.1 (https://github.com/example/alpha-ide/tree/release/2027.1)
     ```
   - the milestone key (`alpha/2027.1/eap1`) is stored in the event's private extended properties, and so are `repository` and `branch` when the schedule has them. People can't see or edit these properties in the calendar UI, but tools that read the calendar can.
2. **Actual state.** The sync lists every event in the calendar. A recurring series counts as one event.
3. **Plan.**
   - **Create:** keys that have no event yet.
   - **Update:** events whose title, dates, description, location, recurrence or busy/free status differ. Updates replace the whole event, so hand edits are reverted.
   - **Delete:** everything else. That includes events added by hand, keys no longer in the schedule, and extra copies of one key.
4. **Apply** (with `--apply`). After applying, the sync re-reads the calendar and checks that the plan is now empty. If it isn't, it exits with code 4.

A changed `repository` or `branch` is an update of every event it applies to. The first sync after the two fields were added updates every event once.

The plan is always computed from the whole current calendar, so the sync is idempotent: a second run finds nothing to do. Events are matched by key, not by title or date, so moving a milestone is one update, and skipping the last EAP is one delete.

**Safeguards.**
- The sync refuses to run if the schedule has validation errors, or if no schedule files are found. That way, an empty or broken schedule can't wipe the calendar.
- It refuses to run if more than `--max-deletes` events (default 5) would be deleted, and changes nothing. The message tells you which number to pass once you have reviewed the deletions.
- With `--backup FILE.ics`, a run that is about to change the calendar first saves every event as it was, in a file that Google Calendar's import reads (Settings → Import & export → Import). Dry runs and runs with nothing to do write no file. The hidden keys are not saved, so re-imported events are unmanaged again; a later sync with `--adopt` can take them over.

## First sync: adoption

The old events have no keys. `--adopt sample/adoption.yaml`, written by the conversion in Part 1, maps each key to the iCalUID of the event it came from. The first sync updates those events in place instead of deleting and recreating them, so the links people already have keep working. On the sample calendar:

```
~ update  beta/2026.3/release         2026-12-08  adopted "Alpha IDE 2026.3 Release"; title "Alpha IDE 2026.3 Release" -> "Beta Studio 2026.3 Release"; description
~ update  beta/2027.1/eap1            2027-01-21  adopted "[Beta Studio] 2027.1 EAP #1"; title "[Beta Studio] 2027.1 EAP #1" -> "Beta Studio 2027.1 EAP 1"; 2027-01-21 10:00 -> all-day 2027-01-21; description; shown as busy -> free
~ update  alpha/2027.1/eap3           2027-03-02  adopted "Alpha IDE 2027.1 EAP 4"; title "Alpha IDE 2027.1 EAP 4" -> "Alpha IDE 2027.1 EAP 3"; description
~ update  alpha/2027.1/rc2            2027-03-23  adopted "Alpha IDE 2027.1 RC #2"; title "Alpha IDE 2027.1 RC #2" -> "Alpha IDE 2027.1 RC 2"; description
~ update  alpha/2027.1.1/release      2027-04-20  adopted "Alpha IDE 2027.1.1 Release"; description
...
- delete  recurring, not in schedule  2026-11-02  "Release sync"
- delete  not in schedule             2026-12-17  "Alpha IDE 2026.3 retro"
- delete  not in schedule             2026-12-24  "Office closed"
- delete  not in schedule             2027-02-16  "SKIPPED: Alpha IDE 2027.1 EAP 3"
0 create, 20 update, 4 delete, 0 unchanged
```

Without the adoption map, the plan would be 20 creates and 24 deletes, and the delete limit stops it. After the first sync every event has its key, and the map isn't needed any more.

## Verified on the test calendar

| Run | Result |
|---|---|
| First sync with `--adopt` | 0 create, 20 update, 4 delete; verified |
| Second sync | "The calendar already matches the schedule." No API writes. |
| An event edited by hand in the calendar | 1 update; reverted |
| An empty `schedule/` | Refused |
| Without `--adopt` | Refused: 24 deletes, more than the limit of 5 |

## TeamCity

- **Validate** gets a read-only dry run step, so reviewers can see what the merge would change in the calendar. The step is informational: the calendar's current state must not fail a pull request.
- **Sync calendar** runs `sync --apply --backup …` on the revision that passed Validate, and keeps the backup as the build's artifact `backup/calendar-before-sync.ics`, so every run that changed the calendar has the state before it next to its log. Only one sync runs at a time. It has two triggers, both **off** until the cutover: one after each successful Validate on `main`, and one nightly at 03:00 Europe/Berlin, which reverts hand edits.
- **Credentials:** the service-account key and the calendar ID are secure project parameters (`env.RELEASE_SYNC_KEY_JSON`, `env.RELEASE_SYNC_CALENDAR_ID`), stored as tokens like the GitHub token in Part 2. TeamCity masks them in build logs.
