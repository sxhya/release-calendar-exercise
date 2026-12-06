"""Report a TeamCity build's result to GitHub as a commit status.

Usage: github_status.py pending | final

TeamCity's own Commit Status Publisher in this setup could not use the
stored GitHub token (GitHub answered 401 although the token works), so the
build reports its status itself. Branch protection on main requires the
status context below, so a failed check blocks the merge.

  pending  posts "pending" (first build step)
  final    asks TeamCity for this build's current status and posts
           "success" or "failure" (last build step, runs even if earlier steps failed)

Environment (set by the TeamCity build configuration):
  GITHUB_TOKEN    token with "Commit statuses: write" on the repository
  GITHUB_REPO     owner/name
  COMMIT_SHA      the commit that was built (TeamCity's build.vcs.number)
  STATUS_CONTEXT  e.g. "TeamCity / Validate"
  BUILD_URL       link shown on the pull request
  TC_SERVER, TC_BUILD_ID, TC_USER, TC_PASSWORD  to read this build's status (final only)

Uses only the standard library, so it runs before any dependencies are installed.
"""
import base64
import json
import os
import sys
import urllib.request


def env(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        sys.exit(f"github_status: environment variable {name} is not set")
    return value


def teamcity_build_status() -> str:
    url = f"{env('TC_SERVER').rstrip('/')}/app/rest/builds/id:{env('TC_BUILD_ID')}/status"
    auth = base64.b64encode(f"{env('TC_USER')}:{env('TC_PASSWORD')}".encode()).decode()
    req = urllib.request.Request(url, headers={"Authorization": f"Basic {auth}", "Accept": "text/plain"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode().strip()          # SUCCESS, FAILURE or UNKNOWN


def post_status(state: str, description: str) -> None:
    body = {"state": state, "context": env("STATUS_CONTEXT"), "description": description,
            "target_url": env("BUILD_URL")}
    req = urllib.request.Request(
        f"https://api.github.com/repos/{env('GITHUB_REPO')}/statuses/{env('COMMIT_SHA')}",
        data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {env('GITHUB_TOKEN')}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.urlopen(req, timeout=30) as r:
        print(f"GitHub commit status '{body['context']}' = {state} ({r.status})")


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) == 2 else ""
    if mode == "pending":
        post_status("pending", "Checks are running")
    elif mode == "final":
        status = teamcity_build_status()
        if status == "SUCCESS":
            post_status("success", "Schedule checks passed")
        else:
            post_status("failure", "Schedule checks failed: see the build log")
    else:
        sys.exit(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
