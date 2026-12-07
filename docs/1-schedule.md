# 1. Schedule as config

## Format

The schedule has one file per product, `schedule/<product>.yaml`:

```yaml
product: alpha              # stable ID, equal to the file name; part of every event key
name: Alpha IDE             # used in event titles
versions:
  - version: "2027.1"       # quoted: unquoted 2027.10 would be read as the number 2027.1
    eaps:
      - {n: 1, freeze: 2027-01-15, date: 2027-01-19}
      - {n: 2, freeze: 2027-01-29, date: 2027-02-02}
    release:
      freeze: 2027-03-23
      date: 2027-03-30
      note: |               # optional, shown in the calendar event
        Target date. Confirm at the 2027.1 kickoff.
```

| Field | Meaning |
|---|---|
| `freeze` | The day the build is cut from the branch. This is the date automation acts on. |
| `date` | The day the EAP or release is published. |
| `n` | The EAP number, which is also its public name ("EAP 2"). Numbers run 1, 2, 3… without gaps. |

To rename a product, change `name` and add `renamed_from: <the old name>` in the same pull request. This confirms that the rename is intended: every event title changes. Without it, the check rejects a changed name as a likely typo. The line can stay afterwards or be deleted later.

All dates are whole days, so time zones can't shift them. Each milestone has a stable key, such as `alpha/2027.1/eap2` or `alpha/2027.1/release`. The sync uses it to find the milestone's calendar event.

## FAQ

**Skipping an EAP means changing its dates.** EAP numbers are public build names, so they stay continuous. The skipped EAP takes the next one's dates, each later EAP moves up one slot, and the last EAP disappears.

```diff
       - {n: 1, freeze: 2027-01-15, date: 2027-01-19}
-      - {n: 2, freeze: 2027-01-29, date: 2027-02-02}
-      - {n: 3, freeze: 2027-02-26, date: 2027-03-02}
+      - {n: 2, freeze: 2027-02-26, date: 2027-03-02}
```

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

- **Recognizes messy titles**, such as `Alpha 2027.1 EAP2` or `[Beta Studio] 2027.1 EAP #1`. Anything that isn't an EAP or release title is reported as "will be deleted by the sync".
- **Applies the reviewed corrections** from `sample/conversion-fixes.yaml`. Each one names its event by UID and gives a reason. These cover the planted 2072.1 typo and the copied release event that is really Beta Studio's.
- **Applies the skip rule** to the `SKIPPED:` event, so Alpha's "EAP 4" becomes EAP 3.
- **Sets freeze dates by convention**, because the old calendar has none: 2 working days before an EAP and 5 before a release. The product owners have to confirm them.
- **Writes `sample/adoption.yaml`**, which maps each milestone to the event it came from. The first sync uses it (Part 3).
- **Prints a report** of every decision.

Nothing else is guessed. With `--no-fixes`, the result keeps the typo and the duplicate, and the validator in Part 2 rejects it.

The result has 11 milestones from 15 events. Three events aren't milestones, and one is the skipped EAP.

| Product | Version | EAPs (publication date) | Release |
|---|---|---|---|
| Alpha IDE | 2026.3 | | 2026-12-08 |
| Alpha IDE | 2027.1 | 01-19, 02-02, 03-02 | 2027-03-30 |
| Beta Studio | 2026.3 | | 2026-12-08 |
| Beta Studio | 2027.1 | 01-21, 02-04, 02-18, 03-04 | 2027-04-08 |
