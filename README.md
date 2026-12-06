# Release calendar as config

The release schedule moves from a hand-edited Google Calendar into this repository. Changes are reviewed and checked in pull requests, and the calendar is generated from the schedule.

| Step | What | Docs |
|---|---|---|
| 0 | Sandbox: TeamCity, test calendar, messy sample export | [docs/0-sandbox.md](docs/0-sandbox.md) |
| 1 | Schedule format; the sample calendar converted into it | [docs/1-schedule.md](docs/1-schedule.md) |
| 2 | Business-rule checks; TeamCity build that blocks bad pull requests | [docs/2-quality-gate.md](docs/2-quality-gate.md) |
| 3 | Idempotent one-way sync to Google Calendar, with a dry run | [docs/3-sync.md](docs/3-sync.md) |
| 4 | Cutover plan: timing, steps, rollback, communication, risks | [docs/4-cutover.md](docs/4-cutover.md) |

To set up the sandbox and run the whole thing end to end, see [demo/README.md](demo/README.md).

## Setup

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

```sh
.venv/bin/python -m pytest -q tests
```
