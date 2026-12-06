import jetbrains.buildServer.configs.kotlin.*
import jetbrains.buildServer.configs.kotlin.buildFeatures.PullRequests
import jetbrains.buildServer.configs.kotlin.buildFeatures.XmlReport
import jetbrains.buildServer.configs.kotlin.buildFeatures.pullRequests
import jetbrains.buildServer.configs.kotlin.buildFeatures.xmlReport
import jetbrains.buildServer.configs.kotlin.buildSteps.script
import jetbrains.buildServer.configs.kotlin.triggers.vcs
import jetbrains.buildServer.configs.kotlin.vcs.GitVcsRoot

/*
 * Validate runs on every pull request to main and on main. It posts its result to GitHub as the
 * commit status "TeamCity / Validate", which branch protection on main requires.
 *
 * The "credentialsJSON:..." values are references to secure values stored in TeamCity
 * (project → Versioned Settings → Tokens), not the secrets themselves.
 */

version = "2026.2"

// Build configurations are objects, and objects can't refer to top-level script values,
// so shared values live in objects too.
object Secrets {
    const val githubToken = "credentialsJSON:3d39fabd-7dd7-404b-b161-1e71fefc5b2d"
}

project {
    description = "Release schedule as config"

    vcsRoot(Repo)
    buildType(Validate)
}

object Repo : GitVcsRoot({
    id("Repo")   // becomes ReleaseCalendar_Repo
    name = "release-calendar-exercise (GitHub)"
    url = "https://github.com/sxhya/release-calendar-exercise.git"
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
        param("env.GITHUB_REPO", "sxhya/release-calendar-exercise")
        param("env.COMMIT_SHA", "%build.vcs.number%")
        param("env.STATUS_CONTEXT", "TeamCity / Validate")
        param("env.BUILD_URL", "http://localhost:8111/buildConfiguration/%system.teamcity.buildType.id%/%teamcity.build.id%")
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
                // Pull request code runs with tokens in its environment: build members' PRs only.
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
