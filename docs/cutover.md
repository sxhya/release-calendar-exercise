# Cutover: from a hand-edited calendar to schedule-as-config

**Strategy:** in place. The existing calendar keeps its ID, link and subscribers. On the first run the sync *adopts* the existing events: it updates them rather than deleting and recreating them. After cutover, people can only read the calendar, and only the sync writes to it.

## When not to do it

- **During a release or freeze week.** The next window is after Alpha/Beta 2026.3 ship on Dec 8. Between Dec 24 and Jan 1 the office is closed. That leaves **Dec 9–18** or **Jan 4–14**, before the first 2027.1 freeze on Jan 15.
- **While Validate is red on `main`,** or while the conversion has fixes that the release managers haven't confirmed.
- **When the dry run shows something nobody can explain:** a *create* (an event that wasn't adopted) or a *delete* without a known reason.
- **When a release manager for either product is away.** They have to confirm the dates and stay reachable for a day afterwards.

## Order of steps

| # | When | Step | Done when |
|---|------|------|-----------|
| 1 | T−5 days | Announce (see below). Ask the owners of non-release events to move them to a team calendar: the weekly *Release sync*, *Alpha IDE 2026.3 retro* and *Office closed*. | Owners have confirmed |
| 2 | T−1 | Freeze manual edits. **Export the calendar** (Settings → Import & export) and attach the `.ics` file to the cutover ticket. This is the rollback copy. | The backup is attached |
| 3 | T−1 | Convert the **fresh export**, not the old sample: `convert export.ics --fixes … --adoption …`. Review the report and the fixes with both release managers. Merge the result as a pull request. | Validate is green on `main` |
| 4 | T | Set people's access to the calendar to **"See all event details"**. The service account keeps "Make changes". | Nobody but the sync can edit |
| 5 | T | Dry run against the real calendar: `sync --adopt sample/adoption.yaml`. Expected result: **0 create, 11 update, 4 delete**. Go through every line. | Every delete is explained |
| 6 | T | Run the TeamCity *Sync calendar* build once with `--adopt … --max-deletes 4`. It applies the changes and verifies that the calendar matches. | "Verified: the calendar now matches the schedule." |
| 7 | T | Run it again without options. | It reports 0 changes, which proves idempotence |
| 8 | T | Turn on the automatic triggers: after each merge to `main`, and nightly to undo any drift. Announce that cutover is done. | |

## Rollback

The sync is one-way and the calendar keeps existing, so rolling back is cheap and needs no data migration:

1. **Pause** the *Sync calendar* build in TeamCity. Nothing writes to the calendar any more.
2. **Restore** people's "Make changes" access. The calendar is hand-editable again, with the adopted events still in place.
3. If an event was wrongly deleted, **re-import** it from the step 2 backup, either with Google Calendar's import or with `dev/seed_test_calendar.py`.

The schedule repository stays as it is, so a second attempt starts from step 4.

## What to tell people

| Who | What changes | What stays the same |
|-----|--------------|---------------------|
| **Release managers** (Alpha, Beta) | To change a date, edit `schedule/<product>.yaml` in a pull request. The checks tell you within minutes if something is wrong, and the calendar updates after the merge. Freeze dates are now part of the schedule. | You still own your product's dates and approve its changes. |
| **Everyone who reads the calendar** (dev, QA, marketing, support) | Each event now shows its build-freeze date and a link to the schedule file. Titles have one consistent format. | Same calendar, same link, same subscription, all-day events on the same dates. |
| **People who added their own events** | Any event that isn't an EAP or a release is deleted by the sync, now and on every run. Move it to a team calendar before T−1. | — |
| **Automation owners** (branching, build bots) | Read freeze and publication dates from the YAML in Git, not from the calendar. | — |

Suggested message: *"From \<date\>, the release calendar is generated from the `release-calendar` repository. The calendar becomes read-only. To change a date, open a pull request (see docs/format.md, which takes 2 minutes). If you have your own events in that calendar, please move them by \<T−1\>, because they will be removed."*

## Risk: the sync deletes the whole calendar

**How it could happen:** a broken or empty schedule, a bad merge, or the wrong calendar ID would make "delete everything not in the config" remove every event that people rely on.

**What the design does about it:**
- **The sync validates first.** It refuses to run if the schedule has any error, and an empty schedule directory counts as an error.
- **Changes need `--apply`.** Without it, the sync only prints a dry run.
- **A deletion limit:** it refuses to delete more than 5 events in one run unless the limit is raised on purpose, after a person has reviewed the dry run.
- **The first run adopts events,** so it updates them instead of deleting and recreating them. The cutover therefore never needs a mass delete.
- **The calendar ID is always passed explicitly,** and there is no default calendar.
- **After applying, the sync re-reads the calendar** and fails the build if it doesn't match the schedule exactly.
- **Recovery:** if all of that fails, the backup from step 2 plus the Git history are enough to rebuild the calendar.
