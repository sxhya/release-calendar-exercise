# Implementation plan

Status: draft, 2026-12-03. Open questions are in [decisions.md](decisions.md); each one has a default, so work can start before all of them are answered.

## Goal

The release schedule moves out of a hand-edited Google Calendar and into this repository, which becomes the only place where it is changed:

1. **Schedule as config.** A file format for products, versions, EAPs and releases, with a freeze date for every milestone. The messy sample calendar is converted into it.
2. **Quality gate.** Checks of the schedule's business rules run on every pull request in TeamCity, and a failing check blocks the merge.
3. **One-way sync.** A script makes the calendar match the config exactly. It is idempotent and has a dry-run mode.
4. **Cutover plan.** One page on how to switch over safely, when not to, how to roll back, and what to tell the teams.

## Approach at a glance

- **Python 3.12+** for all tools: the Google client and service-account access already work, and the TeamCity agent ships Python 3.12, so builds need no Docker.
- **YAML** for the schedule, one file per product.
- **One package** (`release_calendar`) with four commands: `convert`, `validate`, `sync` (dry run by default) and `sync --apply`.
- **TeamCity settings in the repo** (Kotlin DSL), so the pipeline is reviewed and versioned like the schedule.

## Repository layout

```
schedule/
  alpha.yaml, beta.yaml       # the schedule: one file per product
sample/
  calendar-export.ics         # messy input for the conversion
  conversion-fixes.yaml       # reviewed corrections applied during conversion
release_calendar/
  model.py                    # load YAML into typed objects, keeping line numbers
  validate.py                 # business-rule checks
  convert.py                  # .ics -> YAML + report of anomalies
  sync.py                     # plan and apply calendar changes
  gcal.py                     # thin Google Calendar client (fake in tests)
tests/
.teamcity/settings.kts        # TeamCity build configurations
teamcity/docker-compose.yml   # local TeamCity server + agent (already running)
dev/check_calendar_access.py  # service-account access check (already passing)
docs/
  format.md                   # the schedule format, with FAQ examples
  cutover.md                  # Part 4
```

## Part 1: Schedule as config

### Format

```yaml
# schedule/alpha.yaml
product: alpha                # stable ID: lowercase, never renamed
name: Alpha IDE               # display name used in event titles
versions:
  - version: "2026.1"         # must be quoted: unquoted 2026.10 would be read as the number 2026.1
    eaps:
      - {n: 1, freeze: 2026-01-13, date: 2026-01-15}
      - {n: 2, freeze: 2026-01-27, date: 2026-01-29}
      - {n: 3, freeze: 2026-02-10, date: 2026-02-12}
    release: {freeze: 2026-03-10, date: 2026-03-17}
```

- **Every milestone has two dates.** `freeze` is when its build is cut, which is the date the automation acts on. `date` is when it is published. All dates are whole days, so time zones can't introduce off-by-one errors.
- **EAP numbers are explicit and must run 1..N without gaps.** This is how the FAQ cases work:
  - Skipping EAP 2 of 3: EAP 2 takes EAP 3's dates, and EAP 3 is deleted. The published numbering stays continuous.
  - Skipping the last EAP: delete it.
  - Leaving a gap (1, 3) is a validation error whose message explains the rule above.
- **Every milestone has a stable key** derived from the file, such as `alpha/2026.1/eap2` or `alpha/2026.1/release`. The sync uses it to find the matching event, so a date change updates the event instead of deleting and recreating it.

`docs/format.md` documents the format and shows each FAQ case as a before/after diff.

### Converting the sample calendar

`convert` reads the `.ics` export, recognizes titles such as "Alpha 2026.1 EAP 2", and writes the YAML plus a report of everything it couldn't map cleanly. The three planted problems are not fixed by guessing:

| Problem in the export | How it is handled |
| --- | --- |
| Skipped EAP (e.g., EAP 1, 2, 4) | Renumbered according to the skip rule, and listed in the report. |
| Typo in a version (e.g., `2062.1`) | The fix is recorded in `sample/conversion-fixes.yaml`, which a person reviews. |
| Same product version released twice on one day | Reported; the fixes file states which event is kept. |

The calendar has no freeze dates, so the converter fills them in with a convention (see decision D4) and marks them for the product owners to confirm. Events that aren't EAPs or releases, such as a manual "team offsite", are listed as "will be deleted by the sync".

Running `validate` on the conversion *without* the fixes is the demo for Part 2: it must fail with one clear error for each planted problem.

## Part 2: Quality gate

### Checks

| Area | Rule | Severity |
| --- | --- | --- |
| Structure | Required fields present, no unknown fields, valid dates, version written as a string | error |
| Uniqueness | Product IDs unique across files; each version appears once per product | error |
| Version format | `YYYY.N`; the year is within one year of the version's own dates (catches `2062.1`) | error |
| Version order | A product's versions are published in version order | error |
| Milestone order | `freeze` is before `date`; EAPs are in order; the last EAP is before the release | error |
| EAP numbering | Numbers run 1..N without gaps or duplicates | error |
| Conflicts | No two releases of the same product on the same day (D6) | error |
| Calendar sanity | Publication on a weekend (D7) | warning |
| History (stretch) | Milestones already in the past can't be changed or removed; the PR is compared with `main` (D8) | error |

### Error messages

Each message names the file, the line, the milestone, what is wrong and how to fix it:

```
schedule/alpha.yaml:14: Alpha 2026.1: EAP numbers jump from 2 to 4.
  EAP numbers must run 1, 2, 3... without gaps. To skip an EAP, move each later
  EAP's dates up one slot and delete the last one (see docs/format.md#skipping-an-eap).
```

All problems are reported in one run, not just the first. The process exits non-zero if there is any error, and warnings never fail the build.

### Tests

There is a pytest case with a good and a bad schedule for every rule. The validator is tested as hard as the sync, because a check that silently passes is worse than no check.

### TeamCity

There are two build configurations, both defined in `.teamcity/settings.kts`:

- **Validate:**
  - Runs on every pull request and on `main`.
  - Steps: create a venv, install pinned dependencies, run `pytest` and `validate`.
  - Each failed rule shows up as a failed test in TeamCity.
  - The Commit Status Publisher reports the result to the pull request on GitHub.
- **Sync calendar:**
  - Runs on `main` after Validate passes (D11).
  - Only one run at a time.
  - Uses the service-account key, which is stored as a secure TeamCity parameter.

**Blocking the merge is enforced by GitHub, not TeamCity.** Branch protection on `main` requires a pull request and a passing Validate check (D3, A4).

Two constraints of the local setup:

- **GitHub can't reach the local TeamCity,** so webhooks don't work. TeamCity polls the repository for new commits and pull requests about once a minute.
- **TeamCity needs a GitHub token** limited to this repository (A3).

## Part 3: One-way sync

1. **Desired state.**
   - Each milestone in the config becomes one all-day event with the title "Alpha 2026.1 EAP 2" (D9).
   - The description gives the freeze date and says "managed in Git: edit the schedule repository, not this event".
   - The milestone key and a `managed-by` marker are stored in the event's hidden properties. The access check showed they survive a round trip.
2. **Actual state.** The sync reads every event in the calendar. Recurring events are read as whole series, so a manual recurring event is deleted as a whole.
3. **Plan.**
   - **Create** each key that has no event.
   - **Update** events whose title, dates or description differ from the config.
   - **Delete** everything else: events without a key (including manual ones), keys that are no longer in the config, and duplicate events with the same key.
4. **Output.** One line per change, so the dry run reads like a diff:
   ```
   + create  alpha/2026.2/eap1     2026-04-14  "Alpha 2026.2 EAP 1"
   ~ update  alpha/2026.1/release  date 2026-03-10 -> 2026-03-17
   - delete  (manual event)        2026-02-03  "Team offsite"
   ```
5. **Apply.** Without `--apply`, nothing is written.

Properties:

- **Adoption on the first run:** the converter records which existing event each milestone came from. The first sync writes its key into those events instead of deleting and recreating them, so subscribers don't see every event disappear and reappear. See `sample/planted-problems.md` for the expected first-run plan: 0 creates, 11 updates, 4 deletes.
- **Idempotent:** the plan is computed from the full current state, so a second run produces an empty plan. This is tested with an in-memory fake calendar, and live by running it twice against the test calendar.
- **Safeguards:**
  - The sync refuses to run if validation fails.
  - It refuses to delete more than a set number of events in one run unless the limit is raised explicitly (D10).
  - The calendar ID is always passed explicitly.
- **Credentials:** the service-account key stays outside the repository: on disk locally, and as a secure parameter in TeamCity.

## Part 4: Cutover plan

`docs/cutover.md`, one page:

- **Order of steps:**
  1. Announce a short freeze on manual edits.
  2. Back up the calendar as an `.ics` export.
  3. Convert the backup and review the result with the release managers.
  4. Merge the schedule.
  5. Run the sync in dry-run mode against the real calendar and explain every planned deletion.
  6. Make the calendar read-only for people, so that only the service account can write.
  7. Apply the sync, then run it again and confirm the second run does nothing.
  8. Turn on automatic syncing.
- **When not to do it:**
  - During a release or freeze week.
  - While validation fails.
  - When the dry run deletes something nobody can explain.
  - When the schedule owners are unavailable.
- **Rollback:** disable the sync build, restore people's edit rights, and re-import the backup if events were lost. The repository keeps the full history either way.
- **Communication:**

  | Who | What changes | What stays the same |
  | --- | --- | --- |
  | Release managers | They change the schedule through a pull request and get immediate feedback from the checks. | — |
  | People who only read the calendar | Nothing, except that freeze dates now appear in event descriptions. | Same calendar, same link, same event titles. |
  | Anyone who added their own events | They must move those events elsewhere, because the sync deletes them. | — |

- **Risk:** a broken or empty config could wipe the calendar. Three things prevent it: validation runs before every sync, the sync is a dry run by default, and the deletion limit stops a mass delete. A second risk is people editing the calendar and seeing their edits silently reverted; the read-only step prevents that.

## Environment (already set up)

- **TeamCity 2026.2.3 in Docker** (`teamcity/docker-compose.yml`), at http://localhost:8111 on this machine only. There is one Linux agent with Python 3.12 and git. The first-start wizard is still pending (A1).
- **Test Google Calendar,** shared with a service account that can make changes. `dev/check_calendar_access.py` passes. The key is stored outside the repository.
- **This repository** is private on GitHub (see D3).

## Order of work

Each step is one or more commits and has a clear "done when":

| # | Step | Done when |
| --- | --- | --- |
| 1 | Format, model, `docs/format.md` | A hand-written `schedule/*.yaml` loads; the FAQ examples are documented |
| 2 | Sample export and converter | Conversion produces YAML and a report naming the three planted problems |
| 3 | Validator and its tests | The unfixed conversion fails with three clear errors; the fixed one passes |
| 4 | Sync and its tests | The dry run shows the plan; `--apply` twice on the test calendar, and the second run changes nothing; a manual event is removed |
| 5 | TeamCity and GitHub | A PR with a broken schedule shows red and can't be merged; merging a good one updates the calendar |
| 6 | Cutover doc and README | `docs/cutover.md` fits on one page; the README explains how to run everything |

## Out of scope

Multiple calendars, holiday calendars, notifications to people, and an editing UI. The point of the change is that the repository *is* the editing UI.
