# Demo scripts

Run them from the repository root, in this order. They switch to the project's `.venv` by themselves, so plain `python3` works.

| Script | What it does | Changes |
|---|---|---|
| `demo/1_setup.py` | Walks you through the GitHub token, the Google Calendar service account, TeamCity (server, agent, access token, project, secure tokens) and branch protection. Tokens are typed in hidden and saved to `~/.config/release-sync/` (mode 600). `--check` only checks an existing setup. | `~/.config/release-sync/`; optionally starts TeamCity and sets branch protection |
| `demo/2_seed_calendar.py` | Wipes the test calendar, loads the 24 messy events of `sample/calendar-export.ics`, and shows the dry run of the first sync (0 create, 20 update, 4 delete). It's also the rollback for the cutover rehearsal. | The test calendar |
| `demo/3_cutover.py` | Rehearses `docs/4-cutover.md`: checks that Validate is green on `main`, backs up the calendar, runs a dry run, runs the TeamCity build *Sync calendar* with `--adopt`, then runs it again to show that nothing changes. | The test calendar, through TeamCity |
| `demo/4_test_merge_gate.py` | Opens three pull requests: deleting a middle EAP, a release before the last EAP, and a correct FAQ skip. It waits for TeamCity, then checks that only the expected rule fails, that GitHub blocks the two wrong ones, and that it allows the right one. Afterwards it closes them and deletes their branches (`--keep` leaves them open). Nothing is merged. | Three short-lived pull requests |

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # once
python3 demo/1_setup.py
python3 demo/2_seed_calendar.py
python3 demo/3_cutover.py
python3 demo/4_test_merge_gate.py
```

**What you need:** Docker (for example Colima), `git`, the GitHub CLI logged in as someone who can push to the repository (`gh auth login`), and a checkout of `origin/main`.

If you skip `1_setup.py`, scripts 2 and 3 ask for the calendar key and ID once and save them. They ask before changing anything. Pass `--yes` to skip the questions.
