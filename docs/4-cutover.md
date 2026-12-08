# 4. Cutover plan

**Strategy: in place.** The existing calendar keeps its ID, link and subscribers. The first sync adopts the existing events and updates them. After the cutover, people can only read the calendar, and only the sync writes to it.

## When not to do it

- **During a freeze or release week.** The 2026.3 releases ship on Dec 8, and the office is closed Dec 24 – Jan 1. That leaves **Dec 9–18**. In January the 2026.3.1 updates and the first 2027.1 EAP freeze on Jan 7, 8, 14 and 15, so only **Jan 4–6** is left, which is tight.
- **While Validate is red on `main`,** or while the release managers haven't confirmed the conversion fixes and the freeze dates.
- **When the dry run shows something nobody can explain:** a create (an event that wasn't adopted) or a delete without a known reason.
- **When a release manager is away.** They confirm the dates and stay reachable for a day afterwards.

## Steps

| # | When | Step | Done when |
|---|---|---|---|
| 1 | T−5 days | Announce the change (see below). Ask the owners of the non-release events (*Release sync*, the retro, *Office closed*) to move them to a team calendar. | The owners confirm |
| 2 | T−1 | Freeze manual edits. Export the calendar (Settings → Import & export) and attach the `.ics` to the cutover ticket. This export is the rollback copy. | The backup is attached |
| 3 | T−1 | Convert the **fresh** export: `python -m release_calendar.convert export.ics --fixes … --adoption …`. Review the report and the fixes with both release managers, then merge them by pull request. | Validate is green on `main` |
| 4 | T | Set people's access to the calendar to "See all event details". The service account keeps "Make changes to events". | Only the sync can edit |
| 5 | T | Dry run against the real calendar: `python -m release_calendar.sync --adopt sample/adoption.yaml`. On the sample this gives 0 create, 20 update, 4 delete. | Every line is explained |
| 6 | T | Run the TeamCity build *Sync calendar* with the extra options `--adopt sample/adoption.yaml`. | "Verified: the calendar now matches the schedule." |
| 7 | T | Run it again with no options. | "The calendar already matches the schedule." |
| 8 | T | Turn on both triggers in `.teamcity/settings.kts` by pull request: after Validate on `main`, and nightly. Announce that the cutover is done. | |

## Rollback

The sync is one-way and the calendar stays where it is, so rolling back needs no data migration:

1. **Pause** the *Sync calendar* build in TeamCity. Nothing writes to the calendar any more.
2. **Restore** people's "Make changes to events" access. The calendar is hand-editable again, and the adopted events are still in it.
3. If an event was wrongly deleted, **re-import** it with Google Calendar's import (Settings → Import & export). Use the artifact `backup/calendar-before-sync.ics` of the sync build that deleted it, or the step 2 export for the state before the cutover.

The repository stays as it is. A second attempt starts again at step 4.

## What to tell people

| Who | What changes | What stays |
|---|---|---|
| Release managers | Dates are changed in `schedule/<product>.yaml` by pull request. The checks answer within minutes, and the calendar updates after the merge. Freeze dates are now part of the schedule. | They own their product's dates and approve changes to them. |
| Calendar readers | Events show the freeze date and link to the schedule. Titles have one format. | The same calendar, link and subscription, with all-day events on the same dates. |
| People with their own events in the calendar | Anything that isn't an EAP or a release is deleted, now and on every run. | — |
| Automation owners | Read freeze and publication dates from the YAML in Git, not from the calendar. | — |

> From \<date\>, the release calendar is generated from the release-calendar repository and becomes read-only. To change a date, open a pull request (docs/1-schedule.md). If you have your own events in that calendar, please move them by \<T−1\>; they will be removed.

## Risk: the sync deletes the whole calendar

A broken or empty schedule, a bad merge, or the wrong calendar ID could make "delete everything not in the config" remove events people rely on. The safeguards:

- **The schedule is validated first.** The sync refuses to run on any error, and an empty schedule counts as an error.
- **Writes need `--apply`.** Without it, the sync only prints the plan.
- **Deletes are limited.** More than 5 in one run are refused, unless a person raises `--max-deletes` after reviewing the plan.
- **The first run adopts the old events.** It updates them, so the cutover needs no mass delete.
- **No default calendar.** The calendar ID always comes from an explicit option or a TeamCity parameter.
- **Every run is verified.** After applying, the sync re-reads the calendar and fails the build if anything still differs.
- **Recovery.** Every sync build that changes the calendar first saves it as an `.ics` artifact. With the step 2 export and the Git history, that is enough to rebuild the calendar.
