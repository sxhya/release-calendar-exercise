import jetbrains.buildServer.configs.kotlin.*
import jetbrains.buildServer.configs.kotlin.buildFeatures.PullRequests
import jetbrains.buildServer.configs.kotlin.buildFeatures.XmlReport
import jetbrains.buildServer.configs.kotlin.buildFeatures.pullRequests
import jetbrains.buildServer.configs.kotlin.buildFeatures.xmlReport
import jetbrains.buildServer.configs.kotlin.buildSteps.script
import jetbrains.buildServer.configs.kotlin.triggers.finishBuildTrigger
import jetbrains.buildServer.configs.kotlin.triggers.schedule
import jetbrains.buildServer.configs.kotlin.triggers.vcs
import jetbrains.buildServer.configs.kotlin.vcs.GitVcsRoot

/*
 * Validate runs on every pull request to main and on main. It posts its result to GitHub as the
 * commit status "TeamCity / Validate", which branch protection on main requires.
 * Sync calendar makes the Google Calendar match the schedule on main. Its triggers stay off
 * until the cutover (docs/4-cutover.md).
 *
 * The "credentialsJSON:..." values are references to secure values stored in TeamCity
 * (project → Versioned Settings → Tokens), not the secrets themselves.
 */

version = "2026.2"

// Build configurations are objects, and objects can't refer to top-level script values,
// so shared values live in objects too.
object Secrets {
    const val githubToken = "credentialsJSON:3d39fabd-7dd7-404b-b161-1e71fefc5b2d"
    const val calendarKey = "credentialsJSON:039ee393-31de-4be2-8d1d-96ab4c7f2635"   // service-account key JSON
    const val calendarId = "credentialsJSON:1558a61c-5a1f-4b09-82e2-03580acc9ce4"
}

project {
    description = "Release schedule as config"

    vcsRoot(Repo)
    buildType(Validate)
    buildType(SyncCalendar)

    params {
        password("env.RELEASE_SYNC_KEY_JSON", Secrets.calendarKey, display = ParameterDisplay.HIDDEN)
        password("env.RELEASE_SYNC_CALENDAR_ID", Secrets.calendarId, display = ParameterDisplay.HIDDEN)
    }
}

object Repo : GitVcsRoot({
    id("Repo")   // becomes ReleaseCalendar_Repo
    name = "GitHub repository"
    // The only place that names the repository; scripts get it from %vcsroot.url% or the git remote.
    // demo/1_setup.py sets the context parameter repoUrl (Versioned Settings → Context Parameters).
    url = DslContext.getParameter("repoUrl", "https://github.com/sxhya/release-calendar-exercise.git")
    branch = "refs/heads/main"
    branchSpec = "+:refs/heads/main"   // pull request branches come from the Pull Requests feature
    authMethod = password {
        userName = "x-access-token"
        password = Secrets.githubToken
    }
})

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
    description = "Unit tests and schedule checks. Must pass before merging to main."

    vcs { root(Repo) }

    params {
        param("teamcity.git.fetchAllHeads", "true")   // origin/main for the history check

        // For ci/github_status.py
        password("env.GITHUB_TOKEN", Secrets.githubToken, display = ParameterDisplay.HIDDEN)
        param("env.REPO_URL", "%vcsroot.url%")
        param("env.COMMIT_SHA", "%build.vcs.number%")
        param("env.STATUS_CONTEXT", "TeamCity / Validate")
        param("env.TC_SERVER", "%teamcity.serverUrl%")
        param("env.TC_BUILD_ID", "%teamcity.build.id%")
        param("env.TC_USER", "%system.teamcity.auth.userId%")
        param("env.TC_PASSWORD", "%system.teamcity.auth.password%")
    }

    steps {
        script {
            name = "Report 'pending' to GitHub"
            scriptContent = "python3 ci/github_status.py pending"
        }
        Python.setUp(this)
        script {
            name = "Unit tests"
            scriptContent = ".venv/bin/python -m pytest -q --junitxml=build/junit.xml tests"
        }
        script {
            name = "Check the schedule"
            // Also after failed unit tests, so the author always sees the per-rule result.
            executionMode = BuildStep.ExecutionMode.RUN_ON_FAILURE
            scriptContent = """
                set -eu
                if ! git rev-parse -q --verify origin/main >/dev/null; then
                    echo "##teamcity[buildProblem description='origin/main is not available, so the history check cannot run' identity='no-base-ref']"
                    exit 1
                fi
                .venv/bin/python -m release_calendar.validate --teamcity --base-ref origin/main
            """.trimIndent()
        }
        script {
            name = "Calendar changes after merge (dry run)"
            // Read-only and informational: the gate judges the change, not the calendar's current
            // state. If the sync would refuse to run, the build gets a warning.
            scriptContent = """
                set +e
                .venv/bin/python -m release_calendar.sync
                code=${'$'}?
                if [ ${'$'}code -ne 0 ]; then
                    echo "##teamcity[message text='Calendar dry run: the sync would refuse to run (exit code ${'$'}code), see the step log' status='WARNING']"
                fi
                exit 0
            """.trimIndent()
        }
        script {
            name = "Report the result to GitHub"
            executionMode = BuildStep.ExecutionMode.ALWAYS
            scriptContent = "python3 ci/github_status.py final"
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
                // Pull request code runs with the tokens and calendar key in its environment:
                // build members' PRs only.
                filterAuthorRole = PullRequests.GitHubRoleFilter.MEMBER
                filterTargetBranch = "+:refs/heads/main"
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
    maxRunningBuilds = 1
    // Written only by a run that changes the calendar: its events as they were, for Google Calendar's import.
    artifactRules = "backup/calendar-before-sync.ics"

    vcs { root(Repo) }

    params {
        text("sync.extra.args", "", label = "Extra sync options", allowEmpty = true,
             description = "Only for the cutover, e.g. --adopt sample/adoption.yaml. Leave empty otherwise.")
    }

    steps {
        Python.setUp(this)
        script {
            name = "Sync"
            scriptContent = ".venv/bin/python -m release_calendar.sync --apply --backup backup/calendar-before-sync.ics %sync.extra.args%"
        }
    }

    dependencies {
        // Sync exactly the revision that passed Validate.
        snapshot(Validate) { onDependencyFailure = FailureAction.FAIL_TO_START }
    }

    triggers {
        // Off until the cutover; turning them on is a reviewed change to this file.
        finishBuildTrigger {
            enabled = false
            buildType = "${Validate.id}"
            successfulOnly = true
            branchFilter = "+:<default>"
        }
        schedule {   // nightly, to revert edits made in the calendar
            enabled = false
            schedulingPolicy = daily { hour = 3; timezone = "Europe/Berlin" }
            branchFilter = "+:<default>"
            triggerBuild = always()
            withPendingChangesOnly = false
        }
    }
})
