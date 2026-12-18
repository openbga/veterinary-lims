"""Keep development to security scans and the deploy check, and verify release checks."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"


def workflow(name):
    # BaseLoader keeps the trigger key "on" as a string.
    return yaml.load((WORKFLOWS / name).read_text(), Loader=yaml.BaseLoader)


@pytest.mark.parametrize("filename", ["render.yaml", "render.demo.yaml"])
def test_blueprints_keep_the_release_branch_when_the_default_changes(filename):
    blueprint = yaml.safe_load((WORKFLOWS.parents[1] / filename).read_text())
    (service,) = blueprint["services"]
    assert service["branch"] == "main"
    assert service["autoDeployTrigger"] == "off"


def test_application_checks_are_reserved_for_main():
    checks = workflow("checks.yml")
    assert set(checks["on"]) == {"pull_request", "push"}
    assert checks["on"]["push"]["branches"] == ["main", "develop"]
    assert checks["on"]["pull_request"] == {
        "branches": ["main"],
        "types": [
            "opened",
            "synchronize",
            "reopened",
            "ready_for_review",
            "edited",
            "labeled",
            "unlabeled",
        ],
    }
    assert not (WORKFLOWS / "changelog.yml").exists()
    jobs = checks["jobs"]
    assert set(jobs) == {"application", "container-smoke"}
    application = jobs["application"]
    assert (
        application["if"]
        == "github.event_name == 'pull_request' && !github.event.pull_request.draft"
    )
    assert application["name"] == (
        "${{ github.event_name == 'pull_request' && !github.event.pull_request.draft "
        "&& 'application' || 'deferred checks' }}"
    )
    assert application["concurrency"]["cancel-in-progress"] == "true"
    assert "strategy" not in application
    commands = "\n".join(step.get("run", "") for step in application["steps"])
    assert "playwright" not in commands
    assert "tests/test_dockerignore.py" in commands and "tests/test_ci_workflows.py" in commands
    assert "changelog --check" in commands and "makemigrations --check" in commands
    steps = application["steps"]
    assert steps[0]["with"]["fetch-depth"] == "0"
    assert [step["run"] for step in steps if "if" in step] == [
        "uv run python manage.py migrate --noinput"
    ]
    assert next(step["if"] for step in steps if "if" in step) == (
        "steps.changes.outputs.migrations == 'true'"
    )
    assert jobs["container-smoke"]["if"] == "github.event_name == 'push'"


@pytest.mark.parametrize(
    ("paths", "exempt", "migrations", "missing_note"),
    [
        (["README.md", "clients/tests/test_views.py"], False, False, False),
        ([".github/workflows/checks.yml", "docs/roadmap.md"], False, False, False),
        (["clients/views.py"], False, False, True),
        (["docs/pages/clients.json"], False, False, True),
        (["clients/views.py"], True, False, False),
        (["clients/migrations/0001.py"], True, True, False),
        (["clients/views.py", "changelog.d/change.md"], False, False, False),
        (["clients/migrations/0001.py", "changelog.d/change.md"], False, True, False),
    ],
)
def test_release_note_and_migration_decisions(tmp_path, paths, exempt, migrations, missing_note):
    steps = workflow("checks.yml")["jobs"]["application"]["steps"]
    changes = next(step for step in steps if step.get("id") == "changes")
    assert changes["env"]["EXEMPT"] == (
        "${{ contains(github.event.pull_request.labels.*.name, 'no-changelog') "
        "|| github.event.pull_request.user.login == 'dependabot[bot]' }}"
    )
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, env=env, check=True)

    git("init", "-q")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    git("commit", "--allow-empty", "-qm", "Base")
    for path in paths:
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("Change")
    git("add", ".")
    git("commit", "-qm", "Change")

    output = tmp_path / "outputs"
    result = subprocess.run(
        ["bash", "-e", "-c", changes["run"]],
        cwd=tmp_path,
        env=dict(
            env,
            BASE_SHA="HEAD^",
            HEAD_SHA="HEAD",
            EXEMPT=str(exempt).lower(),
            RUNNER_TEMP=str(tmp_path),
            GITHUB_OUTPUT=str(output),
        ),
        capture_output=True,
        text=True,
    )
    assert result.returncode == int(missing_note), result.stderr
    assert ("::error::" in result.stdout) == missing_note
    assert output.read_text().strip() == f"migrations={str(migrations).lower()}"


@pytest.mark.parametrize(
    ("event", "ref", "commit", "allowed"),
    [
        ("workflow_dispatch", "refs/heads/main", "abc", True),
        ("workflow_dispatch", "refs/heads/main", "stale", False),
        ("workflow_dispatch", "refs/heads/develop", "abc", False),
        ("workflow_dispatch", "refs/heads/feature", "abc", False),
        ("workflow_dispatch", "refs/tags/v1", "abc", False),
    ],
)
def test_full_test_candidate(tmp_path, event, ref, commit, allowed):
    command = workflow("full-tests.yml")["jobs"]["candidate"]["steps"][0]["run"]
    result = subprocess.run(
        ["bash", "-e", "-c", command],
        env=dict(
            os.environ,
            GITHUB_EVENT_NAME=event,
            GITHUB_SHA="abc",
            GITHUB_REF=ref,
            CANDIDATE=commit,
            GITHUB_STEP_SUMMARY=str(tmp_path / "summary"),
        ),
        capture_output=True,
        text=True,
    )
    assert (result.returncode == 0) == allowed, result.stderr


def test_full_tests_are_bounded_and_only_run_for_releases():
    full = workflow("full-tests.yml")
    assert set(full["on"]) == {"workflow_dispatch"}
    assert full["on"]["workflow_dispatch"]["inputs"]["candidate"]["required"] == "true"
    assert "github.ref" in full["concurrency"]["group"]
    assert full["concurrency"]["cancel-in-progress"] == "false"
    for name in ("unit", "browser"):
        job = full["jobs"][name]
        assert job["needs"] == "candidate"
        assert int(job["strategy"]["max-parallel"]) <= 2
        commands = "\n".join(step.get("run", "") for step in job["steps"])
        assert commands.index("collectstatic") < commands.index("pytest")


def test_a_push_to_develop_runs_the_deploy_check_before_the_demonstration_deploys():
    """Render deploys develop once the commit's checks pass: this job is what gates it."""
    checks = workflow("checks.yml")
    assert checks["on"]["pull_request"]["branches"] == ["main"]
    smoke = checks["jobs"]["container-smoke"]
    assert smoke["if"] == "github.event_name == 'push'"
    assert smoke["name"] == (
        "${{ github.ref == 'refs/heads/develop' && 'deploy check' || 'container-smoke' }}"
    )
    assert int(smoke["timeout-minutes"]) <= 20
    assert smoke["services"]["postgres"]["image"] == "postgres:17"
    commands = [step.get("run", "") for step in smoke["steps"]]
    order = [
        "docker build",
        "manage.py migrate --noinput",
        "manage.py makemigrations --check --dry-run",
        "manage.py reset_demo --noinput --announce-accounts",
        "/health/",
        "/ready/",
    ]
    positions = [next(i for i, run in enumerate(commands) if part in run) for part in order]
    assert positions == sorted(positions), positions
    reset = next(run for run in commands if "reset_demo" in run)
    assert "-e ALLOW_DEMO_RESET=true" in reset
    assert "-e DEMO_PASSWORD -e DEMO_ADMIN_PASSWORD" in reset
    joined = "\n".join(commands)
    assert "pytest" not in joined and "playwright" not in joined
