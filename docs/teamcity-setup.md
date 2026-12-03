# TeamCity setup: the steps you do by hand

The TeamCity server and one build agent are already running in Docker (`teamcity/docker-compose.yml`). Four steps need you, because they accept a license or create credentials in your name. After that, I can set up everything else through TeamCity's API. This covers actions A1–A3 in [decisions.md](decisions.md), plus the TeamCity token. It takes about 15 minutes.

**Never paste a token into the chat or commit it.** Tokens live only in `~/.config/release-sync/` (readable only by you) and inside TeamCity.

## Before you start

- **Check that both containers are running.** `cd teamcity && docker compose ps` should list `teamcity-server` and `teamcity-agent-1` as `Up`.
- **If docker says "permission denied",** log out and back in once, or run `newgrp docker` in that terminal. Your account was added to the `docker` group after the terminal was opened.
- **Choose the database.** The built-in one (HSQLDB) is fine for this sandbox. If you want PostgreSQL, tell me *before* step 1 and I'll add it to the compose file first. Switching later means migrating the data.

## Step 1. First-start wizard

Open **http://localhost:8111**.

1. **If the page says** "TeamCity server requires technical maintenance. 1 administrator already logged in":
   1. Click **I'm a server administrator, show me the details**.
   2. TeamCity asks for an authentication token and writes it to the server log. Get it with:
      ```sh
      grep -i 'authentication token' teamcity/logs/server/teamcity-server.log | tail -1
      ```

   This happens because my readiness checks opened the page before you did, so TeamCity probably counted one of them as the administrator.
2. **TeamCity First Start:** keep the data directory `/data/teamcity_server/datadir`. It is the path inside the container, stored on your disk as `teamcity/data/server`. Click **Proceed**.
3. **Database connection setup:** choose **Internal (HSQLDB)** and click **Proceed**. Setup takes one or two minutes.
4. **License Agreement:** read it, accept it, choose whether to send anonymous usage statistics, and click **Continue**.
5. **Create Administrator Account:** pick a username and password, store them in your password manager, and click **Create Account**.

**Done when** you see TeamCity's main page with the offer to create a project.

## Step 2. Authorize the build agent

1. In the top menu, open **Agents**, then the **Unauthorized** tab. `agent-1` appears within about a minute of finishing step 1, because the agent retries the connection every minute.
2. Click `agent-1` and then **Authorize**. A comment such as "local Docker agent" is optional.
3. The agent may show "Upgrading" and restart once while it downloads plugins from the server.

**Done when** **Agents → Connected** lists `agent-1` as idle.
**If it doesn't appear:** run `docker compose logs --tail 50 teamcity-agent-1` in `teamcity/`.

## Step 3. A TeamCity token for me

This lets me create the project and its settings through the API.

1. Open your profile: click your name at the top right, then **Profile**.
2. Go to **Access Tokens → Create access token**.
3. Name: `claude-setup`. Expiration: 30 days. Permission scope: **Same as current user**.
4. The token is shown only once. Copy it and save it in your own terminal (input is hidden):
   ```sh
   (umask 077; read -rsp 'Token: ' t; printf '%s' "$t" > ~/.config/release-sync/teamcity-token); echo
   ```

**Done when** `ls -l ~/.config/release-sync/teamcity-token` shows `-rw-------`.

## Step 4. A GitHub token for TeamCity

TeamCity uses it to clone the repository, find pull requests and report check results back to them.

On GitHub, go to **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**:

| Field | Value |
| --- | --- |
| Token name | `teamcity-release-calendar` |
| Expiration | 30 days, or however long the exercise lasts |
| Resource owner | your account |
| Repository access | **Only select repositories** → `release-calendar-exercise` |
| Contents | Read-only: to clone the repository and read the TeamCity settings in `.teamcity/` |
| Pull requests | Read-only: to find pull request branches to build |
| Commit statuses | **Read and write**: to show the check result on the pull request |
| Metadata | Read-only (GitHub adds it automatically) |

The token has no write access to code. Save it the same way:

```sh
(umask 077; read -rsp 'Token: ' t; printf '%s' "$t" > ~/.config/release-sync/github-token-teamcity); echo
```

## Step 5. Tell me it's ready

Then I'll do the rest through the API, reading the tokens from the files without printing them:

- **Project:** create a "Release Calendar" project with a GitHub connection that uses the token from step 4.
- **Build settings:** take them from this repository's `.teamcity/settings.kts`, so the build configurations are reviewed and versioned like the schedule. That file is written in step 5 of [plan.md](plan.md#order-of-work).
- **Calendar key:** add the service-account key as a secure parameter that TeamCity masks in logs. I'll do this only after you confirm it (A5).
- **Check:** confirm that a test build runs on `agent-1`.

Making GitHub refuse to merge failing pull requests is a separate step on GitHub (A4). It depends on decision D3: a public repository or a paid plan.

## Useful commands

Run these from `teamcity/`:

```sh
docker compose ps                        # status
docker compose logs -f teamcity-server   # follow the server log
docker compose stop                      # stop; start again with: docker compose start
docker compose down                      # remove containers; data in teamcity/data is kept
docker compose up -d                     # (re)create and start
```

The containers don't start automatically after a reboot. Run `docker compose up -d` again.

## When the exercise is over

- **Revoke both tokens:** in your TeamCity profile under **Access Tokens**, and on GitHub under **Fine-grained tokens**.
- **Remove the Google access:** delete the service account's key in Google Cloud, or the whole `release-sync-test` project.
