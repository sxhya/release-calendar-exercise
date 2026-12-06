"""Post the TeamCity build's result to GitHub as a commit status.

    python3 ci/github_status.py pending   # first step of the build
    python3 ci/github_status.py final     # last step, runs even if earlier steps failed

TeamCity's Commit Status Publisher got 401 from GitHub with the stored token in this setup,
so the build posts the status itself. Branch protection on main requires STATUS_CONTEXT.

Environment, set by the build configuration: GITHUB_TOKEN, GITHUB_REPO, COMMIT_SHA,
STATUS_CONTEXT, BUILD_URL, and for "final" TC_SERVER, TC_BUILD_ID, TC_USER, TC_PASSWORD
to read the build's status. Standard library only: it runs before dependencies are installed.
"""
import base64
import json
import os
import sys
import urllib.request


def env(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        sys.exit(f"github_status: {name} is not set")
    return value


def build_status() -> str:
    """SUCCESS, FAILURE or UNKNOWN, as TeamCity sees the running build."""
    url = f"{env('TC_SERVER').rstrip('/')}/app/rest/builds/id:{env('TC_BUILD_ID')}/status"
    auth = base64.b64encode(f"{env('TC_USER')}:{env('TC_PASSWORD')}".encode()).decode()
    req = urllib.request.Request(url, headers={"Authorization": f"Basic {auth}", "Accept": "text/plain"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode().strip()


def post(state: str, description: str) -> None:
    body = {"state": state, "context": env("STATUS_CONTEXT"), "description": description,
            "target_url": env("BUILD_URL")}
    req = urllib.request.Request(
        f"https://api.github.com/repos/{env('GITHUB_REPO')}/statuses/{env('COMMIT_SHA')}",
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
        if build_status() == "SUCCESS":
            post("success", "Schedule checks passed")
        else:
            post("failure", "Schedule checks failed: see the build log")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
