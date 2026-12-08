# 1. Schedule as config

## Format

The schedule has one file per product, `schedule/<product>.yaml`:

```yaml
product: alpha              # stable ID, equal to the file name; part of every event key
name: Alpha IDE             # used in event titles
repository: example/alpha-ide   # GitHub repository, owner/name
versions:
  - version: "2027.1"       # quoted: unquoted 2027.10 would be read as the number 2027.1
    branch: "release/2027.1"    # the branch the builds are cut from
    eaps:
      - {n: 1, freeze: 2027-01-15, date: 2027-01-19}
      - {n: 2, freeze: 2027-01-29, date: 2027-02-02}
    rcs:
      - {n: 1, freeze: 2027-03-12, date: 2027-03-16}
    release:
      freeze: 2027-03-23
      date: 2027-03-30
      note: |               # optional, shown in the calendar event
        Target date. Confirm at the 2027.1 kickoff.

  - version: "2027.1.1"     # an update of 2027.1, released after it
    branch: "release/2027.1"
    rcs:
      - {n: 1, freeze: 2027-04-09, date: 2027-04-13}
    release: {freeze: 2027-04-13, date: 2027-04-20}
```

| Field | Meaning |
|---|---|
| `version` | `YEAR.V` for a major version, `YEAR.V.W` for its updates (`2027.1.1`, `2027.1.2`, …). `YEAR.V.0` is the major version itself and is written `YEAR.V`. |
| `repository` | The product's GitHub repository, `owner/name`. Optional for now; the check doesn't look at it yet. |
| `branch` | The branch the version's builds are cut from. An update is usually built from its major version's branch. Quote it, so that a branch like `271` stays a name and not a number. Optional for now; the check doesn't look at it yet. |
| `eaps`, `rcs` | Early access builds, then release candidates. Each has its number `n`, which is also its public name ("EAP 2", "RC 1"). Numbers run 1, 2, 3… without gaps. Both lists are optional: updates usually have RCs and no EAPs. |
| `freeze` | The day the build is cut from the branch. This is the date automation acts on. |
| `date` | The day the EAP, RC or release is published. |

A version's milestones come in this order: its EAPs, then its RCs, then the release. Major versions are released in version order. An update is released after its major version and after the updates before it, but it may come after a newer major version: 2026.3.2 can ship after 2027.1.

To rename a product, change `name` and add `renamed_from: <the old name>` in the same pull request. This confirms that the rename is intended: every event title changes. Without it, the check rejects a changed name as a likely typo. The line can stay afterwards or be deleted later.

All dates are whole days, so time zones can't shift them. Each milestone has a stable key, such as `alpha/2027.1/eap2`, `alpha/2027.1/rc1` or `alpha/2027.1.1/release`. The sync uses it to find the milestone's calendar event.

## FAQ

**Skipping an EAP means changing its dates.** EAP numbers are public build names, so they stay continuous. The skipped EAP takes the next one's dates, each later EAP moves up one slot, and the last EAP disappears.

```diff
       - {n: 1, freeze: 2027-01-15, date: 2027-01-19}
-      - {n: 2, freeze: 2027-01-29, date: 2027-02-02}
-      - {n: 3, freeze: 2027-02-26, date: 2027-03-02}
+      - {n: 2, freeze: 2027-02-26, date: 2027-03-02}
```

RCs are skipped the same way.

**Skipping the last EAP means deleting it.**

```diff
       - {n: 2, freeze: 2027-01-29, date: 2027-02-02}
-      - {n: 3, freeze: 2027-02-26, date: 2027-03-02}
```

Deleting an EAP in the middle leaves a gap (1, 3), and the check in Part 2 rejects it with this rule in its message.

## Converting the sample calendar

```sh
python -m release_calendar.convert sample/calendar-export.ics --fixes sample/conversion-fixes.yaml --adoption sample/adoption.yaml
```

The converter:

- **Recognizes messy titles**, such as `Alpha 2027.1 EAP2`, `[Beta Studio] 2027.1 EAP #1`, `Alpha IDE 2027.1 RC #2`, `beta studio 2027.1 release candidate 2` or `Alpha 2026.3.1 RC1`. Anything that isn't an EAP, RC or release title is reported as "will be deleted by the sync".
- **Applies the reviewed corrections** from `sample/conversion-fixes.yaml`. Each one names its event by UID and gives a reason. These cover the planted 2072.1 typo and the copied release event that is really Beta Studio's.
- **Applies the skip rule** to the `SKIPPED:` event, so Alpha's "EAP 4" becomes EAP 3.
- **Sets freeze dates by convention**, because the old calendar has none: 2 working days before an EAP or an RC and 5 before a release. The product owners have to confirm them.
- **Sets repositories and branches** from `sample/conversion-fixes.yaml`, because the old calendar mostly doesn't have them. Each product has a `repository` and a `branch_pattern` (Alpha: `release/{year}.{minor}`, Beta: `{yy}{minor}`, which gives `271`). An update gets its major version's branch. The product owners have to confirm these too.
- **Reads branches and repositories written into event descriptions**, as lines like `Branch: release/2026.3`, `branch = 271` or `Repo: github.com/example/beta-studio`. These lines are taken out of the note. A stated branch replaces the convention for its version, and the version's updates inherit it. If two events of a version disagree, the release event's branch wins. The repository in the conversion config always wins. Every disagreement, with a convention, between events, or with the config, is listed in the report.
- **Writes `sample/adoption.yaml`**, which maps each milestone to the event it came from. The first sync uses it (Part 3).
- **Prints a report** of every decision.

Nothing else is guessed. With `--no-fixes`, the result keeps the typo and the duplicate, and the validator in Part 2 rejects it.

The result has 20 milestones from 24 events. Three events aren't milestones, and one is the skipped EAP.

| Product | Version | Branch | EAPs | RCs | Release |
|---|---|---|---|---|---|
| Alpha IDE | 2026.3 | `release/2026.3` | | | 2026-12-08 |
| Alpha IDE | 2026.3.1 | `release/2026.3` | | 01-12 | 2027-01-21 |
| Alpha IDE | 2027.1 | `release/2027.1` | 01-19, 02-02, 03-02 | 03-16, 03-23 | 2027-03-30 |
| Alpha IDE | 2027.1.1 | `release/2027.1` | | 04-13 | 2027-04-20 |
| Beta Studio | 2026.3 | `263` | | | 2026-12-08 |
| Beta Studio | 2026.3.1 | `263` | | | 2027-01-14 |
| Beta Studio | 2027.1 | `271` | 01-21, 02-04, 02-18, 03-04 | 03-18, 03-25 | 2027-04-08 |

Dates are publication dates.
