"""Shared helpers for the demo scripts: local config, git/gh, the TeamCity REST API."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"

# Run under the project's venv, which has the Google libraries, even when started with plain python3.
if Path(sys.prefix).resolve() != VENV.resolve():
    if not (VENV / "bin" / "python").exists():
        sys.exit(f"No virtual environment in {VENV}. Create it first:\n"
                 "  python3 -m venv .venv && .venv/bin/pip install -r requirements.txt")
    os.execv(VENV / "bin" / "python", [str(VENV / "bin" / "python"), *sys.argv])

sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(line_buffering=True)   # keep our lines in order with child processes

CONFIG = Path.home() / ".config" / "release-sync"
GITHUB_TOKEN = CONFIG / "github-token-teamcity"
TEAMCITY_TOKEN = CONFIG / "teamcity-token"
ENV_FILE = CONFIG / "env"            # RELEASE_SYNC_KEY_FILE and RELEASE_SYNC_CALENDAR_ID

TEAMCITY_URL = os.environ.get("TEAMCITY_URL", "http://localhost:8111")
PROJECT = os.environ.get("TEAMCITY_PROJECT", "ReleaseCalendar")   # the TeamCity project ID
VALIDATE = f"{PROJECT}_Validate"
SYNC = f"{PROJECT}_SyncCalendar"
VCS_ROOT = f"{PROJECT}_Repo"
STATUS_CONTEXT = "TeamCity / Validate"


def step(title: str) -> None:
    print(f"\n=== {title}")


def fail(message: str) -> None:
    sys.exit(f"\nERROR: {message}")


def confirm(question: str, assume_yes: bool = False) -> bool:
    if assume_yes:
        print(f"{question} [y/N] y (--yes)")
        return True
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def wait_for_user(what: str) -> None:
    input(f"\n{what}\nPress Enter when done (Ctrl-C to stop)... ")


# Local configuration in ~/.config/release-sync/, readable only by the user.

def save_secret(path: Path, value: str) -> None:
    CONFIG.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(value)
    os.chmod(path, 0o600)
    print(f"Saved {path} (mode 600).")


def read_secret(path: Path) -> str:
    if not path.exists():
        fail(f"{path} is missing. Run demo/1_setup.py first.")
    return path.read_text().strip()


def read_env() -> dict[str, str]:
    values = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            m = re.match(r"\s*(?:export\s+)?(\w+)=(.*)", line)
            if m:
                values[m[1]] = m[2].strip().strip("'\"")
    for name in ("RELEASE_SYNC_KEY_FILE", "RELEASE_SYNC_CALENDAR_ID"):
        if os.environ.get(name):
            values[name] = os.environ[name]
    return values


def calendar_config(ask: bool = False) -> tuple[str, str]:
    """The service-account key file and the calendar ID. If they are not set yet, or if ask, asks for them
    (Enter keeps the current value), copies the key into ~/.config/release-sync/ and saves both."""
    env = read_env()
    key, calendar = env.get("RELEASE_SYNC_KEY_FILE", ""), env.get("RELEASE_SYNC_CALENDAR_ID", "")
    if ask or not key or not calendar:
        if not ask:
            print(f"The test calendar is not configured yet ({ENV_FILE} is missing).")
        keys = sorted(CONFIG.glob("*.json"))
        key = key or (str(keys[0]) if len(keys) == 1 else "")
        key = input(f"Path to the service-account JSON key [{key}]: ").strip() or key
        calendar = input(f"Calendar ID [{calendar}]: ").strip() or calendar
        if not key or not calendar:
            fail("Both the key file and the calendar ID are needed (demo/1_setup.py explains where to get them).")
        src = Path(key).expanduser().resolve()
        if not src.exists():
            fail(f"{src} does not exist.")
        dst = CONFIG.resolve() / src.name
        if src != dst:
            CONFIG.mkdir(mode=0o700, parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            print(f"Copied the key to {dst}. You can delete the downloaded copy.")
        dst.chmod(0o600)
        save_secret(ENV_FILE, f"export RELEASE_SYNC_KEY_FILE={dst}\nexport RELEASE_SYNC_CALENDAR_ID={calendar}\n")
        key = str(dst)
    key = str(Path(key).expanduser())
    os.environ["RELEASE_SYNC_KEY_FILE"], os.environ["RELEASE_SYNC_CALENDAR_ID"] = key, calendar
    return key, calendar


# git and the GitHub CLI

def run(*cmd: str, cwd: Path = ROOT, check: bool = True, capture: bool = True) -> subprocess.CompletedProcess:
    p = subprocess.run(cmd, cwd=cwd, text=True, capture_output=capture)
    if check and p.returncode:
        fail(f"{' '.join(cmd)} failed:\n{(p.stderr or p.stdout or '').strip()}")
    return p


def repo_slug() -> str:
    from release_calendar.sync import github_repo
    url = run("git", "remote", "get-url", "origin").stdout.strip()
    slug = github_repo(url)
    if not slug:
        fail(f"origin ({url}) is not a GitHub repository.")
    return slug


def gh_api(path: str, *args: str) -> object:
    return json.loads(run("gh", "api", path, *args).stdout or "null")


def require_gh() -> None:
    if run("gh", "auth", "status", check=False).returncode:
        fail("The GitHub CLI is not logged in. Run: gh auth login")


# TeamCity REST API

class TeamCity:
    def __init__(self, token: str | None = None):
        self.token = token or read_secret(TEAMCITY_TOKEN)

    def request(self, method: str, path: str, body: str | dict | None = None,
                content_type: str = "application/json", accept: str = "application/json"):
        data = None
        if body is not None:
            data = (json.dumps(body) if isinstance(body, dict) else body).encode()
        req = urllib.request.Request(f"{TEAMCITY_URL}{path}", data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}", "Content-Type": content_type, "Accept": accept})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                text = r.read().decode()
        except urllib.error.HTTPError as e:
            fail(f"TeamCity {method} {path}: HTTP {e.code} {e.read().decode()[:300]}")
        except urllib.error.URLError as e:
            fail(f"TeamCity at {TEAMCITY_URL} is not reachable ({e.reason}). Is it running? (cd teamcity && docker compose up -d)")
        return json.loads(text) if accept == "application/json" and text else text

    def builds(self, locator: str, fields: str = "build(id,number,state,status,statusText,branchName,webUrl)") -> list[dict]:
        q = urllib.parse.quote(locator, safe=":(),")
        return self.request("GET", f"/app/rest/builds?locator={q}&fields={fields}").get("build", [])

    def check_for_changes(self) -> None:
        """Ask TeamCity to poll GitHub now instead of within the next minute."""
        self.request("POST", f"/app/rest/vcs-root-instances/commitHookNotification?locator=vcsRoot:(id:{VCS_ROOT})",
                     accept="text/plain")

    def queue(self, build_type: str, properties: dict[str, str] | None = None) -> int:
        body = {"buildType": {"id": build_type}}
        if properties:
            body["properties"] = {"property": [{"name": k, "value": v} for k, v in properties.items()]}
        return self.request("POST", "/app/rest/buildQueue", body)["id"]

    def wait(self, build_id: int, timeout: int = 900) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            b = self.request("GET", f"/app/rest/builds/id:{build_id}?fields=id,number,state,status,statusText,webUrl")
            if b["state"] == "finished":
                return b
            time.sleep(5)
        fail(f"TeamCity build {build_id} did not finish within {timeout}s.")

    def log(self, build_id: int) -> str:
        return self.request("GET", f"/downloadBuildLog.html?buildId={build_id}", accept="text/plain")

    def step_output(self, build_id: int, step_name: str) -> list[str]:
        """The lines a build step printed, without TeamCity's timestamps."""
        lines, inside = [], False
        for line in self.log(build_id).splitlines():
            if re.search(r"\]\s*\S?:\s+Step \d+/\d+: ", line):
                inside = f": {step_name} (" in line
            elif inside and (m := re.search(r"\[Step \d+/\d+\] (.*)$", line)) and not re.match(
                    r"(Content of |Starting: |in directory: |Process exited with code )", m[1]):
                lines.append(m[1].rstrip())
        return lines

    def failed_tests(self, build_id: int) -> list[tuple[str, str]]:
        data = self.request("GET", f"/app/rest/testOccurrences?locator=build:(id:{build_id}),status:FAILURE"
                                   "&fields=testOccurrence(name,details)")
        return [(t["name"], t.get("details", "")) for t in data.get("testOccurrence", [])]
