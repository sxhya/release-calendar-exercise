import jetbrains.buildServer.configs.kotlin.*
import jetbrains.buildServer.configs.kotlin.buildFeatures.PullRequests
import jetbrains.buildServer.configs.kotlin.buildFeatures.XmlReport
import jetbrains.buildServer.configs.kotlin.buildFeatures.commitStatusPublisher
import jetbrains.buildServer.configs.kotlin.buildFeatures.pullRequests
import jetbrains.buildServer.configs.kotlin.buildFeatures.xmlReport
import jetbrains.buildServer.configs.kotlin.buildSteps.script
import jetbrains.buildServer.configs.kotlin.triggers.finishBuildTrigger
import jetbrains.buildServer.configs.kotlin.triggers.schedule
import jetbrains.buildServer.configs.kotlin.triggers.vcs
import jetbrains.buildServer.configs.kotlin.vcs.GitVcsRoot

/*
 * TeamCity settings for the release calendar, versioned with the schedule.
 *
 *   Validate       on every pull request to main and on main: unit tests + schedule checks.
 *                  The result is published to GitHub as a commit status; branch protection
 *                  on main requires it, so a bad schedule change can't be merged.
 *   Sync calendar  after Validate passes on main, and nightly: makes the Google Calendar
 *                  match the schedule. Its triggers stay off until the cutover (docs/cutover.md).
 *
 * Secrets are not in this file: the "credentialsJSON:..." values are references to secure
 * values stored in TeamCity.
 */

version = "2026.2"

// Secure-value references (TeamCity → project → Versioned Settings → Tokens). Kept in an object:
// build configurations are objects too, and objects can't refer to top-level script values.
object Secrets {
    const val githubToken = "credentialsJSON:3d39fabd-7dd7-404b-b161-1e71fefc5b2d"
    const val calendarKey = "credentialsJSON:039ee393-31de-4be2-8d1d-96ab4c7f2635"   // service-account key JSON
    const val calendarId = "credentialsJSON:1558a61c-5a1f-4b09-82e2-03580acc9ce4"     // Google Calendar ID
}

project {
    description = "Release schedule as config: checks on pull requests, one-way sync to Google Calendar"

    vcsRoot(Repo)
    buildType(Validate)
    buildType(SyncCalendar)

    params {
        password("env.RELEASE_SYNC_KEY_JSON", Secrets.calendarKey, display = ParameterDisplay.HIDDEN)
        password("env.RELEASE_SYNC_CALENDAR_ID", Secrets.calendarId, display = ParameterDisplay.HIDDEN)
        // The commit status publisher doesn't resolve a credentialsJSON reference in its own settings,
        // but it does resolve a %parameter% that holds one.
        password("github.token", Secrets.githubToken, display = ParameterDisplay.HIDDEN)
    }
}

object Repo : GitVcsRoot({
    id("Repo")   // TeamCity prefixes it with the project ID: ReleaseCalendar_Repo
    name = "release-calendar-exercise (GitHub)"
    url = "https://github.com/sxhya/release-calendar-exercise.git"
    branch = "refs/heads/main"
    branchSpec = "+:refs/heads/main"   // pull request branches are added by the Pull Requests feature
    authMethod = password {
        userName = "x-access-token"
        password = Secrets.githubToken
    }
})

// Shared first step: a fresh venv with the pinned dependencies.
object Python {
    fun setUp(steps: BuildSteps) = steps.script {
        name = "Set up Python"
        scriptContent = """
            set -eu
            python3 -m venv .venv
            .venv/bin/pip install --quiet --disable-pip-version-check -r requirements.txt
        """.trimIndent()
    }
}

object Validate : BuildType({
    name = "Validate"
    description = "Unit tests and schedule checks. Required to pass before merging to main."

    vcs { root(Repo) }

    params {
        // Fetch all branches on checkout, so origin/main is there for the history check.
        param("teamcity.git.fetchAllHeads", "true")
    }

    steps {
        Python.setUp(this)
        script {
            name = "Unit tests"
            scriptContent = ".venv/bin/python -m pytest -q --junitxml=build/junit.xml tests"
        }
        script {
            name = "Check the schedule"
            // One TeamCity test per rule (failed rules show their messages), compared with main
            // so that already published milestones can't be changed.
            scriptContent = """
                set -eu
                if ! git rev-parse -q --verify origin/main >/dev/null; then
                    echo "##teamcity[buildProblem description='origin/main is not available, so the history check cannot run' identity='no-base-ref']"
                    exit 1
                fi
                .venv/bin/python -m release_calendar validate --teamcity --base-ref origin/main
            """.trimIndent()
        }
        script {
            name = "Calendar changes this would cause (dry run)"
            // Read-only: shows reviewers what the calendar will look like after the merge.
            // Informational: the merge gate judges the change, not the calendar's current state
            // (manual events in the calendar must not turn every pull request red). If the sync
            // would refuse to run (e.g. too many deletions), the build gets a visible warning.
            scriptContent = """
                set +e
                .venv/bin/python -m release_calendar sync
                code=${'$'}?
                if [ ${'$'}code -ne 0 ]; then
                    echo "##teamcity[message text='Calendar dry run: the sync would refuse to run (exit code ${'$'}code), see the step log' status='WARNING']"
                fi
                exit 0
            """.trimIndent()
        }
    }

    triggers {
        vcs { branchFilter = "+:<default>\n+:pull/*" }
    }

    features {
        pullRequests {
            vcsRootExtId = "${Repo.id}"
            provider = github {
                authType = token { token = Secrets.githubToken }
                // Only repository members' PRs are built: the dry run step uses the calendar key.
                filterAuthorRole = PullRequests.GitHubRoleFilter.MEMBER
                filterTargetBranch = "+:refs/heads/main"
            }
        }
        commitStatusPublisher {
            vcsRootExtId = "${Repo.id}"
            publisher = github {
                githubUrl = "https://api.github.com"
                authType = personalToken { token = "%github.token%" }   // see github.token above
            }
        }
        xmlReport {
            reportType = XmlReport.XmlReportType.JUNIT
            rules = "+:build/junit.xml"
        }
    }
})

object SyncCalendar : BuildType({
    name = "Sync calendar"
    description = "Makes the Google Calendar match the schedule on main."
    maxRunningBuilds = 1   // never two syncs at once

    vcs { root(Repo) }

    params {
        text("sync.extra.args", "", label = "Extra sync options",
             description = "Only for the cutover, e.g. --adopt sample/adoption.yaml --max-deletes 4. Leave empty otherwise.",
             allowEmpty = true)
    }

    steps {
        Python.setUp(this)
        script {
            name = "Sync"
            scriptContent = ".venv/bin/python -m release_calendar sync --apply %sync.extra.args%"
        }
    }

    dependencies {
        // Sync exactly the revision that passed Validate.
        snapshot(Validate) { onDependencyFailure = FailureAction.FAIL_TO_START }
    }

    triggers {
        // Off until cutover step 8 (docs/cutover.md); turning them on is a reviewed change to this file.
        finishBuildTrigger {
            enabled = false
            buildType = "${Validate.id}"
            successfulOnly = true
            branchFilter = "+:<default>"
        }
        schedule {
            enabled = false
            schedulingPolicy = daily { hour = 3; timezone = "Europe/Berlin" }
            branchFilter = "+:<default>"
            triggerBuild = always()
            withPendingChangesOnly = false
        }
    }
})
