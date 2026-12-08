# 2. Quality gate

A schedule change reaches `main` only through a pull request that passes the checks.

## The checks

```sh
python -m release_calendar.validate [--base-ref origin/main] [--today YYYY-MM-DD] [--teamcity]
```

`release_calendar/validate.py` reports every problem at once. Each problem gives the file and line, what is wrong, and how to fix it. Errors fail the check. Warnings are printed but don't fail it.

| Rule | Checks | |
|---|---|---|
| `yaml` | Valid YAML with no duplicate fields. YAML silently keeps only the last of two duplicate fields. | error |
| `structure` | Required fields, unknown fields (with a "did you mean"), real dates, product ID equal to the file name | error |
| `version-format` | `"YEAR.N"`, or `"YEAR.N.U"` for an update, quoted; `YEAR.N.0` is written `YEAR.N` | error |
| `duplicate-product` | Product IDs and names are unique | error |
| `duplicate-version` | A version appears once per product | error |
| `version-year` | Dates are within a year of the version year, which catches the 2072.1 typo | error |
| `release-missing` | Every version has a release | error |
| `eap-numbering` | EAPs are numbered 1..N with no gaps or duplicates, and listed in order | error |
| `rc-numbering` | The same for RCs | error |
| `milestone-order` | Freeze comes before publication; EAPs, then RCs, then the release, each in order | error |
| `version-order` | Major versions are released in version order; an update after its major version and the updates before it. An update may follow a newer major version. | error |
| `release-conflict` | No two releases of one product on the same day | error |
| `history` | Milestones published before today (Europe/Berlin) are unchanged on `--base-ref`, and nothing new is dated in the past | error |
| `product-name` | A product's name is the same as on `--base-ref`, unless the file confirms the rename with `renamed_from: <old name>` | error |
| `same-day` | Two milestones of one product on the same day | warning |
| `weekend` | A freeze or publication on a Saturday or Sunday | warning |

The `repository` and `branch` fields are read but not checked yet.

The `history` rule makes a skip after the freeze possible: the EAP isn't published yet, so its dates can still move. Once it's published, it's history. If the base ref has no `schedule/` directory yet, which is the case for the first import, the history and product-name checks are skipped with a note.

Running the checks on the conversion without the reviewed fixes finds exactly the three planted problems:

```
schedule/alpha.yaml:14: error: Alpha IDE 2026.3 is released twice on 2026-12-08 (lines 6 and 14).
    Each version appears once per product. If this entry belongs to another product, move it to that product's file; if it's a copy, delete it.

schedule/beta.yaml:13: error: Beta Studio 2027.1: EAP numbers jump from 1 to 3.
    EAP numbers must run 1, 2, 3... without gaps. To skip an EAP, give it the dates of the next one and so on, then delete the last EAP; to skip the last EAP, just delete it. See docs/1-schedule.md#faq.
    Note: 2072.1 has an EAP 2; if '2072.1' is a typo for 2027.1, fixing it closes this gap.

schedule/beta.yaml:19: error: Beta Studio 2072.1 EAP 2 is dated 2027-02-04, far from version year 2072.
    Did you mean 2027.1? It has EAPs 1, 3, 4. Move this EAP 2 there. Other checks of this version are skipped until this is fixed.
```

Because of the typo, the check reports the cause once, with a suggestion, and skips the errors that would follow from it.

## TeamCity

`.teamcity/settings.kts` defines the **Validate** build. It runs on every pull request to `main` (members' pull requests only, because the build has a GitHub token in its environment) and on `main`:

1. It reports `pending` to GitHub.
2. It creates a venv and installs `requirements.txt`.
3. It runs the unit tests. They show up on the build's Tests tab. They test the code on a frozen copy of the converted sample (`tests/data/converted/`), never on `schedule/`, so a schedule change can't break them.
4. It runs `validate --teamcity --base-ref origin/main`, even if the unit tests failed. Each rule appears as a TeamCity test, and a failed rule shows its messages. This is the only step that judges `schedule/`.
5. It reports `success` or `failure` to GitHub. This step always runs.

TeamCity's Commit Status Publisher got 401 from GitHub in this setup, so `ci/github_status.py` posts the commit status from the build itself. Its context is `TeamCity / Validate`. It takes the repository from the TeamCity Git root's URL and the build's link from TeamCity's REST API, so nothing in it names this repository or server.

### Done by hand

1. **Project:** create a project from the repository URL with the GitHub token, then turn on **Versioned Settings**: synchronized, settings format Kotlin, use settings from VCS, sandbox mode.
   - Set the context parameter `repoUrl` to the repository's URL under **Versioned Settings → Context Parameters** (`demo/1_setup.py` does it). It is the only place where `settings.kts` names the repository; without it, TeamCity builds this repository, the default.
   - With a project ID other than `ReleaseCalendar`, set `TEAMCITY_PROJECT` for the demo scripts.
2. **Token:** store the GitHub token in TeamCity under **Versioned Settings → Tokens**. `settings.kts` refers to it as `credentialsJSON:<uuid>`. Tokens created before versioned settings is turned on don't resolve.
3. **Branch protection on `main`** (GitHub, on a public repository):
   - require a pull request (0 approvals);
   - require the status check `TeamCity / Validate` and an up-to-date branch;
   - apply the rules to admins;
   - no force pushes or deletions.

A pull request with a failing schedule shows a red `TeamCity / Validate` check, and GitHub disables the merge button.
