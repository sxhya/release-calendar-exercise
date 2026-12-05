# Schedule format

The release schedule lives in `schedule/`, one YAML file per product. It is the single source of truth: the release calendar is generated from it, and changes go through pull requests that the checks below must pass.

## A product file

```yaml
# schedule/alpha.yaml
product: alpha                # stable ID, same as the file name; never renamed
name: Alpha IDE               # display name, used in calendar event titles
versions:
  - version: "2027.1"         # always in quotes
    eaps:
      - {n: 1, freeze: 2027-01-15, date: 2027-01-19}
      - {n: 2, freeze: 2027-01-29, date: 2027-02-02}
      - {n: 3, freeze: 2027-02-26, date: 2027-03-02}
    release:
      freeze: 2027-03-23
      date: 2027-03-30
      note: |                 # optional; shown in the calendar event
        Target date. Confirm at the 2027.1 kickoff.
```

| Field | Where | Required | Meaning |
| --- | --- | --- | --- |
| `product` | file | yes | Lowercase ID (`a-z`, digits, `-`). Must match the file name. It is part of every calendar event's key, so it never changes. |
| `name` | file | yes | Display name. Unique across products. |
| `versions` | file | yes | List of versions, oldest first. |
| `version` | version | yes | `YEAR.N`, in quotes. Unquoted, YAML reads `2026.10` as the number `2026.1`. |
| `eaps` | version | no | List of EAPs, in number order. |
| `release` | version | yes | The release. A version without one can't be planned. |
| `n` | EAP | yes | EAP number: 1, 2, 3... without gaps. |
| `freeze` | EAP, release | yes | Date the build is cut. This is the date the automation acts on. |
| `date` | EAP, release | yes | Publication date. This is what the calendar shows. |
| `note` | EAP, release | no | Free text for the calendar event, e.g. a release-notes link. |

All dates are whole days, `YYYY-MM-DD`, in the company time zone (Europe/Berlin). There are no times, so time zones can't shift a date.

### Keys and calendar events

Each milestone has a key built from the file: `alpha/2027.1/eap2`, `alpha/2027.1/release`. The sync stores the key in the calendar event, so changing a milestone's dates updates its event instead of deleting and recreating it. Each milestone becomes one all-day event on `date`, titled `Alpha IDE 2027.1 EAP 2` or `Alpha IDE 2027.1 Release`. The event description shows the freeze date and the note. Events that aren't in the schedule are deleted, including ones created by hand.

## Checking a change locally

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m release_calendar validate                          # all rules except history
.venv/bin/python -m release_calendar validate --base-ref origin/main   # plus the history check, as on a PR
```

It prints every problem with file and line, and exits with 1 if there is at least one error. Warnings never fail the check. TeamCity runs the same command on every pull request and reports each rule as a test.

## Rules

| Rule | Checks | Example message |
| --- | --- | --- |
| `yaml` | Valid YAML, no field written twice in one block | `field 'name' appears twice in the same block (first on line 2).` |
| `structure` | Required fields present, no unknown fields, real dates | `Alpha IDE 2027.1 EAP 1: unknown field 'freez'.` → *Did you mean 'freeze'?* |
| `version-format` | Version is a quoted `YEAR.N` | `Alpha IDE: version 2027.1 must be a quoted string.` |
| `duplicate-product` | Product IDs and names are unique | `product name 'Alpha IDE' is also used in alpha.yaml.` |
| `duplicate-version` | Each version appears once per product | `Alpha IDE 2026.3 is released twice on 2026-12-08 (lines 7 and 15).` |
| `version-year` | A version's dates are within a year of its version year | `Beta Studio 2072.1 EAP 2 is dated 2027-02-04, far from version year 2072.` → *Did you mean 2027.1? It has EAPs 1, 3.* |
| `release-missing` | Every version has a release | `Alpha IDE 2027.1 has no release.` |
| `eap-numbering` | EAPs numbered 1..N, no gaps or duplicates, listed in order | `Alpha IDE 2027.1: EAP numbers jump from 2 to 4.` |
| `milestone-order` | Freeze before publication; EAPs in order; release after the last EAP | `Alpha IDE 2027.1 Release (2027-03-01) is not after EAP 3 (2027-03-02).` |
| `version-order` | Versions released in version order | `Alpha IDE 2027.2 is released on 2027-03-23, before 2027.1 (2027-03-30).` |
| `release-conflict` | No two releases of one product on the same day | `Alpha IDE 2027.1 and 2027.2 are both released on 2027-03-30.` |
| `same-day` *(warning)* | No two milestones of one product on the same day | `Alpha IDE: 2027.1 Release and 2027.2 EAP 1 are published on the same day, 2027-03-30.` |
| `weekend` *(warning)* | Nothing frozen or published on Saturday or Sunday | `Alpha IDE 2027.1 EAP 1 is published on a Saturday, 2027-01-23.` |
| `history` | Published milestones (dated before today) are not changed, removed or added | `Alpha IDE 2027.1 EAP 1, published on 2027-01-19, had its dates changed (...)` |

Every message also says how to fix the problem. A full example:

```
schedule/beta.yaml:20: error: Beta Studio 2072.1 EAP 2 is dated 2027-02-04, far from version year 2072.
    Did you mean 2027.1? It has EAPs 1, 3, 4. Move this EAP 2 there and delete the 2072.1 entry. (Other checks of this version are skipped until this is fixed.)
```

When one mistake causes several symptoms, the root cause is reported and the follow-on errors are suppressed or point back to it. In the example above, the typo version gets no "has no release" error, and the gap in 2027.1 says that 2072.1 has the missing EAP.

`history` needs the base branch (`--base-ref`). It runs on pull requests and is skipped when the base branch has no schedule yet.

## FAQ

### Moving a milestone

Change its dates. The calendar event is updated in place.

```diff
     release:
-      freeze: 2027-03-23
-      date: 2027-03-30
+      freeze: 2027-03-30
+      date: 2027-04-06
```

### Skipping an EAP

EAP numbers are public build names ("EAP 3"), so they stay continuous: the next build after EAP 2 is always called EAP 3, whenever it ships. Skipping an EAP therefore means **changing its dates**: the skipped EAP takes the dates of the next one, each later EAP moves up one slot, and the last EAP is deleted.

Skipping Alpha IDE 2027.1 EAP 2 (the build planned for 02-02 ships on 03-02 instead):

```diff
     eaps:
       - {n: 1, freeze: 2027-01-15, date: 2027-01-19}
-      - {n: 2, freeze: 2027-01-29, date: 2027-02-02}
-      - {n: 3, freeze: 2027-02-26, date: 2027-03-02}
+      - {n: 2, freeze: 2027-02-26, date: 2027-03-02}
```

Deleting EAP 2 alone would leave 1, 3, and the check rejects it:

```
schedule/alpha.yaml:18: error: Alpha IDE 2027.1: EAP numbers jump from 1 to 3.
    EAP numbers must run 1, 2, 3... without gaps. To skip an EAP, give it the dates of the next one and so on,
    then delete the last EAP; to skip the last EAP, just delete it. See docs/format.md#skipping-an-eap.
```

Skipping an EAP after its freeze date but before its publication is allowed. Only published milestones are fixed.

### Skipping the last EAP

There is no later EAP to take its slot, so delete it.

```diff
       - {n: 2, freeze: 2027-01-29, date: 2027-02-02}
-      - {n: 3, freeze: 2027-02-26, date: 2027-03-02}
     release:
```

### Adding a version

Append it at the end of `versions`, with its EAPs and release. The version goes in quotes.

```diff
+
+  - version: "2027.2"
+    eaps:
+      - {n: 1, freeze: 2027-05-03, date: 2027-05-05}
+    release: {freeze: 2027-07-13, date: 2027-07-20}
```

### What you can't do

- **Change or delete a published milestone.** Once its `date` has passed, it is the record of what shipped. The `history` check rejects the change.
- **Add a milestone dated in the past.** If a past release really is missing from the record, add it in a separate pull request that explains why. Reviewers can merge it past the check deliberately.
- **Rename a product ID or a version.** Both are part of the event keys. A rename deletes the old events and creates new ones.
- **Edit the calendar directly.** The next sync reverts the change.
