# Decisions for you

These are the choices that are yours to make, plus a few actions only you can do. The plan is in [plan.md](plan.md).

**How to use this file:** fill in the **Decision** line, or just tell me. If an item is still open when I reach it, I go with the recommendation. The exception is items marked **needs you**, which I can't decide or do on your behalf.

## Before I start

### D1. Sample calendar export — *blocks Part 1*

The task assumes a messy export of about 15 events. The test calendar is empty, and I haven't seen an export.

- **a)** You have one: put it in `sample/calendar-export.ics`.
- **b)** I write a realistic one: two fictional products, about 15 EAP and release events, a skipped EAP, a version typo, one same-day release conflict, and one or two manual events (for example "Team offsite") to exercise deletion.

Also: should I load it into the test calendar, so the cutover and the sync can be rehearsed against a messy calendar?

**Recommendation:** b) if nothing was provided, and yes, load it.
**Decision:**

### D2. Language and config format — *blocks everything*

- **a)** Python 3.12+ and YAML. Google access already works in Python, and the TeamCity agent ships Python 3.12. YAML is the most familiar format for people editing by hand. Its traps (unquoted `2026.10` becomes the number `2026.1`) are caught by the validator.
- **b)** Python and TOML: stricter and fewer traps, but less familiar.
- **c)** Kotlin, matching the TeamCity DSL: slower to build, and the Google tooling isn't set up.

**Recommendation:** a).
**Decision:**

## Making merges actually blocked

### D3. Repository visibility or GitHub plan — *needs you; blocks the merge-blocking part of Part 2*

The repository is **private**, and GitHub Free doesn't enforce branch protection on private repositories. Without it, TeamCity shows a red check, but the Merge button still works.

- **a)** Make the repository public. Nothing secret is committed: the calendar key is stored outside the repo, and `Test task` and `What I did` are excluded locally. Check first that the task allows publishing your solution.
- **b)** Keep it private and use GitHub Pro or a Team plan.
- **c)** Keep it private on Free and only demonstrate the red check, explaining that branch protection would enforce it.

**Recommendation:** a) if publishing is allowed; otherwise b).
**Decision:**

## Business rules (these shape the validator)

### D4. Freeze dates for the converted schedule

The old calendar has only publication dates, so the conversion needs a rule to fill in freeze dates. Owners confirm them afterwards.

- EAP: freeze **2 working days** before publication?
- Release: freeze **5 working days** before publication?

**Recommendation:** the values above, all flagged in the conversion report.
**Decision:**

### D5. What "skipping an EAP" means

- **a)** EAP numbers stay continuous. Skipping EAP 2 of 3 means EAP 2 takes EAP 3's dates and EAP 3 is deleted. Skipping the last one just deletes it. This explains why the task treats the last EAP separately.
- **b)** Skipping means postponing: only the skipped EAP's own dates change.

**Recommendation:** a).
**Decision:**

### D6. What counts as a date conflict

The task's wording, "two releases of the same product version on the same day", fits two readings, so I propose to cover both:

- **a)** The same product version has two release entries. **Error.**
- **b)** Two releases of the same product fall on the same day. **Error.**
- **c)** A release and an EAP of the same product fall on the same day. **Warning?**

**Recommendation:** a) and b) are errors, c) is a warning.
**Decision:**

### D7. Weekends and holidays

- **a)** Publication on a weekend is a warning, so deliberate exceptions remain possible. No holiday calendar.
- **b)** Publication on a weekend is an error.
- **c)** Also check public holidays (which country?).

**Recommendation:** a).
**Decision:**

### D8. Protecting the past (stretch goal)

Milestones whose date has already passed can't be changed or deleted, which keeps the calendar a true history. This needs the check to compare the pull request with `main`.

**Recommendation:** yes, after the core checks are done.
**Decision:**

## Sync behaviour

### D9. What calendar events look like

- Titles: "Alpha 2026.1 EAP 2" and "Alpha 2026.1 Release", matching the old calendar so readers notice no change.
- Freeze dates:
  - **a)** in the event description;
  - **b)** as separate events, such as "Alpha 2026.1 EAP 2 — freeze" (twice as many events, more visible to developers).

**Recommendation:** a).
**Decision:**

### D10. Deletion limit

The sync refuses to delete more than **N** events in one run unless the limit is raised for that run. The first cutover sync will need it raised on purpose.

**Recommendation:** N = 5.
**Decision:**

### D11. When the sync runs

- **a)** Automatically after every merge to `main` that passes validation.
- **b)** Additionally every night, to revert manual edits to the calendar.
- **c)** Only when someone clicks Run in TeamCity.

**Recommendation:** a) and b).
**Decision:**

### D12. Showing the dry-run plan on pull requests

The PR build could also show the calendar changes a pull request would cause. For that, PR builds need the calendar key.

- **a)** Yes, with the same key, limiting PR builds to repository members so that pull requests from forks can't reach the key.
- **b)** Yes, with a second, read-only service account. Safer, but you need to create it and share the calendar with it read-only.
- **c)** No: the plan is only visible in the sync build after the merge.

**Recommendation:** a) for this sandbox, and describe b) as the production setup.
**Decision:**

## Cutover

### D13. Cutover strategy

- **a)** In place: keep the existing calendar, back it up, then let the sync take it over. Subscribers notice nothing.
- **b)** New calendar: the sync fills a fresh calendar while the old one stays untouched. Zero risk to the old data, but everyone must subscribe to the new calendar.

**Recommendation:** a). Losing subscribers is a bigger practical risk than a backed-up edit.
**Decision:**

## Actions only you can do

The TeamCity steps (A1, A2, the TeamCity token for me, and A3) are described click by click in [teamcity-setup.md](teamcity-setup.md).

| # | Action | Notes |
| --- | --- | --- |
| A1 | Finish the TeamCity first-start wizard at http://localhost:8111 | It includes accepting the JetBrains license, which is a legal agreement in your name. Database: the internal one is fine for this sandbox; say if you want PostgreSQL, and I'll add it to the compose file first. Then create the admin account. |
| A2 | Authorize `agent-1` | Agents → Unauthorized → Authorize. Or give me a TeamCity access token, and I'll do it and configure the project through the API. |
| A3 | Create a GitHub token for TeamCity | Fine-grained, **this repository only**. Permissions: Contents read, Pull requests read, Commit statuses read and write. Enter it in TeamCity directly; don't paste it into chat or the repository. |
| A4 | Protect `main` on GitHub | Require a pull request and a passing Validate check. This needs D3. I can set it up with `gh` if you allow it. |
| A5 | Give TeamCity the calendar key | Upload the service-account key as a secure parameter in the TeamCity project. Not into the repository. |
| A6 | Change the repository's visibility, if D3 = a) | I can do it with `gh` once you confirm. |
