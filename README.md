# Release calendar as config

The release schedule moves from a hand-edited Google Calendar into this repository. Changes are reviewed and checked in pull requests, and the calendar is generated from the schedule.

| Step | What | Docs |
|---|---|---|
| 0 | Sandbox: TeamCity, test calendar, messy sample export | [docs/0-sandbox.md](docs/0-sandbox.md) |
| 1 | Schedule format; the sample calendar converted into it | [docs/1-schedule.md](docs/1-schedule.md) |

## Setup

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

```sh
.venv/bin/python -m pytest -q tests
```
