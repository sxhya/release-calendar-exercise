"""Post the TeamCity build's result to GitHub as a commit status.

    python3 ci/github_status.py pending   # first step of the build
    python3 ci/github_status.py final     # last step, runs even if earlier steps failed

TeamCity's Commit Status Publisher got 401 from GitHub with the stored token in this setup,
so the build posts the status itself. Branch protection on main requires STATUS_CONTEXT.

Environment, set by the build configuration: GITHUB_TOKEN, REPO_URL (the VCS root's URL, which
names the repository), COMMIT_SHA, STATUS_CONTEXT, and TC_SERVER, TC_BUILD_ID, TC_USER, TC_PASSWORD
to read the build's status and its link from TeamCity. Standard library only: it runs before
dependencies are installed.
"""
import base64
import json
import os
import re
import sys
import urllib.request


def env(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        sys.exit(f"github_status: {name} is not set")
    return value


def teamcity(field: str) -> str:
    """A field of the running build (status, webUrl), read from TeamCity's REST API with the build's own credentials."""
    url = f"{env('TC_SERVER').rstrip('/')}/app/rest/builds/id:{env('TC_BUILD_ID')}?fields={field}"
    auth = base64.b64encode(f"{env('TC_USER')}:{env('TC_PASSWORD')}".encode()).decode()
    req = urllib.request.Request(url, headers={"Authorization": f"Basic {auth}", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)[field]


def github_repo() -> str:
    """owner/name from the VCS root's URL (https://github.com/owner/name.git or git@github.com:owner/name)."""
    m = re.search(r"github\.com[:/]+([^/]+/[^/]+?)(?:\.git)?/?$", env("REPO_URL"))
    if not m:
        sys.exit(f"github_status: REPO_URL {env('REPO_URL')} is not a GitHub repository")
    return m[1]


def post(state: str, description: str) -> None:
    body = {"state": state, "context": env("STATUS_CONTEXT"), "description": description,
            "target_url": teamcity("webUrl")}   # TeamCity's public URL, not the agent's server address
    req = urllib.request.Request(
        f"https://api.github.com/repos/{github_repo()}/statuses/{env('COMMIT_SHA')}",
        data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {env('GITHUB_TOKEN')}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(req, timeout=30) as r:
        print(f"GitHub status '{body['context']}': {state} ({r.status})")


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) == 2 else ""
    if mode == "pending":
        post("pending", "Checks are running")
    elif mode == "final":
        if teamcity("status") == "SUCCESS":   # SUCCESS, FAILURE or UNKNOWN
            post("success", "Schedule checks passed")
        else:
            post("failure", "Schedule checks failed: see the build log")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
