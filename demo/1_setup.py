"""Set up the sandbox: GitHub token, Google Calendar, TeamCity, branch protection.

    python3 demo/1_setup.py          # interactive, step by step
    python3 demo/1_setup.py --check  # only check what is already set up

Tokens are typed in hidden and saved in ~/.config/release-sync/ (mode 600), never in the repository:
  github-token-teamcity  fine-grained GitHub token that TeamCity uses
  teamcity-token         TeamCity access token that these scripts use
  env                    RELEASE_SYNC_KEY_FILE and RELEASE_SYNC_CALENDAR_ID
"""
from __future__ import annotations

import argparse
import getpass
import json
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from common import (CONFIG, ENV_FILE, GITHUB_TOKEN, PROJECT, ROOT, STATUS_CONTEXT, SYNC, TEAMCITY_TOKEN,
                    TEAMCITY_URL, VALIDATE, TeamCity, confirm, fail, read_env, repo_slug, run, save_secret,
                    step, wait_for_user)


def github_repo_ok(token: str, slug: str) -> bool:
    req = urllib.request.Request(f"https://api.github.com/repos/{slug}", headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=30):
            return True
    except urllib.error.HTTPError:
        return False


def ask_secret(prompt: str, existing: Path) -> str | None:
    """None means: keep the saved one."""
    if existing.exists() and confirm(f"{existing} already exists. Keep it?"):
        return None
    return getpass.getpass(f"{prompt} (input is hidden): ").strip()


def setup_github(slug: str) -> None:
    step("1. GitHub token for TeamCity")
    print(f"""TeamCity uses this token to clone {slug}, find pull requests and post the check result.
On GitHub: Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token

  Repository access   Only select repositories → {slug.split('/')[1]}
  Contents            Read-only     (clone, read .teamcity/settings.kts)
  Pull requests       Read-only     (find pull request branches)
  Commit statuses     Read and write (post "{STATUS_CONTEXT}")
  Metadata            Read-only     (added automatically)
""")
    token = ask_secret("Paste the GitHub token", GITHUB_TOKEN)
    if token is not None:
        if not github_repo_ok(token, slug):
            fail(f"The token can't read {slug}. Check that the repository is selected in the token.")
        save_secret(GITHUB_TOKEN, token)


def setup_calendar() -> None:
    step("2. Google Calendar")
    print("""The sync writes to a test calendar through a Google service account.

  1. console.cloud.google.com: create a project, then APIs & Services → Library → enable "Google Calendar API".
  2. IAM & Admin → Service accounts → Create service account (no roles needed).
     Open it → Keys → Add key → Create new key → JSON. A .json key file downloads.
  3. calendar.google.com: create a calendar whose name contains "test"
     (the seed script only wipes calendars named like that).
  4. Calendar settings → Share with specific people → add the service account's e-mail
     (...@...iam.gserviceaccount.com) with "Make changes to events".
  5. Calendar settings → Integrate calendar → copy the Calendar ID.
""")
    env = read_env()
    key = input(f"Path to the JSON key [{env.get('RELEASE_SYNC_KEY_FILE', '')}]: ").strip() or env.get("RELEASE_SYNC_KEY_FILE")
    calendar = input(f"Calendar ID [{env.get('RELEASE_SYNC_CALENDAR_ID', '')}]: ").strip() or env.get("RELEASE_SYNC_CALENDAR_ID")
    if not key or not calendar:
        fail("Both the key and the calendar ID are needed.")
    src = Path(key).expanduser().resolve()
    if not src.exists():
        fail(f"{src} does not exist.")
    dst = CONFIG / src.name
    if src != dst:
        CONFIG.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        print(f"Copied the key to {dst}. You can delete the downloaded copy.")
    dst.chmod(0o600)
    save_secret(ENV_FILE, f"export RELEASE_SYNC_KEY_FILE={dst}\nexport RELEASE_SYNC_CALENDAR_ID={calendar}\n")
    print("Checking access (creates, reads back and deletes one test event)...")
    if subprocess.run([sys.executable, "dev/check_calendar_access.py", str(dst), calendar], cwd=ROOT).returncode:
        fail("The service account can't use the calendar. Check step 4 (sharing).")


def teamcity_up() -> bool:
    try:
        urllib.request.urlopen(f"{TEAMCITY_URL}/login.html", timeout=5)
        return True
    except urllib.error.HTTPError:
        return True          # it answers, e.g. with the maintenance page
    except (urllib.error.URLError, OSError):
        return False


def setup_teamcity(slug: str) -> None:
    step("3. TeamCity server and agent")
    if not teamcity_up():
        print("TeamCity is not running. It needs Docker (e.g. Colima) and about 16 GB of disk.")
        if confirm("Start it now with docker compose?"):
            for d in ("data/server", "data/agent-conf", "logs/server"):
                (ROOT / "teamcity" / d).mkdir(parents=True, exist_ok=True)
            run("docker", "compose", "up", "-d", cwd=ROOT / "teamcity", capture=False)
            print("Waiting for the server", end="", flush=True)
            for _ in range(60):
                if teamcity_up():
                    break
                print(".", end="", flush=True)
                time.sleep(5)
            print()
    print(f"""In {TEAMCITY_URL}:
  1. First start: keep the data directory, choose Internal (HSQLDB), accept the license, create an admin account.
     If it says "technical maintenance ... administrator already logged in", the token it asks for is in:
       grep -i 'authentication token' teamcity/logs/server/teamcity-server.log | tail -1
  2. Agents → Unauthorized → agent-1 → Authorize.
  3. Your profile → Access Tokens → Create access token (scope: same as current user).""")
    token = ask_secret("Paste the TeamCity access token", TEAMCITY_TOKEN)
    if token is not None:
        version = TeamCity(token).request("GET", "/app/rest/server/version", accept="text/plain")
        print(f"TeamCity {version}: token works.")
        save_secret(TEAMCITY_TOKEN, token)

    step("4. TeamCity project")
    tc = TeamCity()
    if not project_exists(tc):
        wait_for_user(f"""Create the project:
  1. Administration → Projects → Create project → From a repository URL
       Repository URL  https://github.com/{slug}.git
       Username        x-access-token
       Password        the GitHub token from step 1
     Project ID {PROJECT}. For another ID, set TEAMCITY_PROJECT to it before running the demo scripts.
  2. Project → Versioned Settings: Synchronization enabled, settings format Kotlin,
     "Use settings from VCS", sandbox mode. Apply, and import the settings from .teamcity.""")
        if not project_exists(tc):
            fail(f"No project {PROJECT} in TeamCity yet.")
    set_repo_url(tc, slug)

    secrets = re.findall(r'const val (\w+) = "(credentialsJSON:[^"]+)"', (ROOT / ".teamcity/settings.kts").read_text())
    print("\n.teamcity/settings.kts refers to these TeamCity secure tokens:")
    for name, ref in secrets:
        print(f"  {name:12} {ref}")
    print("They exist only on the TeamCity server where they were created. On a new server, create them and\n"
          "replace the values in 'object Secrets' (then commit by pull request).")
    if confirm("Create the three secure tokens in this TeamCity now?"):
        key, calendar = read_env().get("RELEASE_SYNC_KEY_FILE"), read_env().get("RELEASE_SYNC_CALENDAR_ID")
        values = {"githubToken": GITHUB_TOKEN.read_text().strip(),
                  "calendarKey": Path(key).expanduser().read_text(), "calendarId": calendar}
        for name, value in values.items():
            ref = tc.request("POST", f"/app/rest/projects/id:{PROJECT}/secure/tokens", value,
                             content_type="text/plain", accept="text/plain")
            print(f"  {name:12} {ref}")


CONTEXT_PARAMETERS = f"/app/rest/projects/id:{PROJECT}/versionedSettings/contextParameters"


def repo_url_status(tc: TeamCity, slug: str) -> tuple[str, str, dict[str, str]]:
    """(the URL this checkout's repository has, the URL TeamCity builds, all context parameters)."""
    params = {p["name"]: p["value"] for p in tc.request("GET", CONTEXT_PARAMETERS).get("versionedSettingsContextParameter", [])}
    default = re.search(r'getParameter\("repoUrl", "([^"]+)"\)', (ROOT / ".teamcity/settings.kts").read_text())
    return f"https://github.com/{slug}.git", params.get("repoUrl") or (default[1] if default else ""), params


def set_repo_url(tc: TeamCity, slug: str) -> None:
    """settings.kts takes the repository's URL from the context parameter repoUrl; point it at this repository."""
    wanted, current, params = repo_url_status(tc, slug)
    if params.get("repoUrl") == wanted:
        print(f"Context parameter repoUrl is {wanted}.")
        return
    params["repoUrl"] = wanted
    tc.request("PUT", CONTEXT_PARAMETERS, {"versionedSettingsContextParameter": [
        {"name": k, "value": v} for k, v in params.items()]})
    print(f"Set the context parameter repoUrl to {wanted} (TeamCity was building {current or 'nothing'}).\n"
          "TeamCity now reloads .teamcity/settings.kts with it.")


def project_exists(tc: TeamCity) -> bool:
    ids = {b["id"] for b in tc.request("GET", "/app/rest/buildTypes?fields=buildType(id)").get("buildType", [])}
    return {VALIDATE, SYNC} <= ids


PROTECTION = {
    "required_status_checks": {"strict": True, "contexts": [STATUS_CONTEXT]},
    "enforce_admins": True,
    "required_pull_request_reviews": {"required_approving_review_count": 0},
    "restrictions": None, "allow_force_pushes": False, "allow_deletions": False,
}


def setup_protection(slug: str) -> None:
    step("5. Branch protection on main")
    print(f"""GitHub refuses to merge into main unless:
  - the change comes through a pull request,
  - its last commit has "{STATUS_CONTEXT}" = success and the branch is up to date with main,
  - and the same applies to admins; no force pushes or deletion.
This needs a public repository (or a paid plan).""")
    if confirm("Apply it now with the GitHub CLI (as you)?"):
        p = subprocess.run(["gh", "api", "-X", "PUT", f"repos/{slug}/branches/main/protection", "--input", "-"],
                           input=json.dumps(PROTECTION), text=True, capture_output=True)
        if p.returncode:
            fail(f"GitHub refused: {p.stdout or p.stderr}")
        print("Branch protection is on.")


def check(slug: str) -> int:
    results = []

    def line(ok: bool, what: str, detail: str = "") -> None:
        results.append(ok)
        print(f"  {'✓' if ok else '✗'} {what}{': ' + detail if detail else ''}")

    print(f"Repository {slug}, config in {CONFIG}")
    line(GITHUB_TOKEN.exists() and github_repo_ok(GITHUB_TOKEN.read_text().strip(), slug), "GitHub token reads the repository")

    env = read_env()
    key, calendar = env.get("RELEASE_SYNC_KEY_FILE"), env.get("RELEASE_SYNC_CALENDAR_ID")
    if key and calendar:
        from release_calendar.gcal import GoogleCalendar
        try:
            cal = GoogleCalendar.connect(calendar, key)
            line(True, "Google Calendar", f"{cal.label}, {len(cal.list_events())} event(s)")
        except Exception as e:   # noqa: BLE001 - report any failure
            line(False, "Google Calendar", str(e)[:200])
    else:
        line(False, "Google Calendar", f"not configured in {ENV_FILE}")

    if not teamcity_up():
        line(False, "TeamCity", f"not reachable at {TEAMCITY_URL}")
    elif not TEAMCITY_TOKEN.exists():
        line(False, "TeamCity token", f"{TEAMCITY_TOKEN} missing")
    else:
        tc = TeamCity()
        line(True, "TeamCity", tc.request("GET", "/app/rest/server/version", accept="text/plain"))
        line(project_exists(tc), f"TeamCity project {PROJECT} with Validate and Sync calendar")
        if project_exists(tc):
            wanted, current, _ = repo_url_status(tc, slug)
            line(current == wanted, "TeamCity builds this repository", current)
        agents = tc.request("GET", "/app/rest/agents?locator=authorized:true,connected:true&fields=count")["count"]
        line(agents > 0, "TeamCity agent connected and authorized", f"{agents}")

    p = subprocess.run(["gh", "api", f"repos/{slug}/branches/main/protection"], capture_output=True, text=True)
    contexts = json.loads(p.stdout).get("required_status_checks", {}).get("contexts", []) if p.returncode == 0 else []
    line(STATUS_CONTEXT in contexts, "Branch protection requires the TeamCity check")
    print("All set." if all(results) else "Some parts are missing: run demo/1_setup.py without --check.")
    return 0 if all(results) else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="only check the existing setup")
    a = ap.parse_args()
    slug = repo_slug()
    if a.check:
        return check(slug)
    for tool in ("git", "gh", "docker"):
        if not shutil.which(tool):
            fail(f"'{tool}' is not installed.")
    setup_github(slug)
    setup_calendar()
    setup_teamcity(slug)
    setup_protection(slug)
    step("Done")
    print("Check everything with: python3 demo/1_setup.py --check")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("\nStopped.")
