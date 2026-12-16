"""Check focused pull requests, full release tests and integrated batches."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

from tools.ci.pr_checks import selected_tests

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"


def workflow(name):
    # BaseLoader keeps the trigger key "on" as a string.
    return yaml.load((WORKFLOWS / name).read_text(), Loader=yaml.BaseLoader)


def test_automatic_checks_run_one_application_job_and_smoke_test_main():
    checks = workflow("checks.yml")
    assert set(checks["on"]) == {"pull_request", "push"}
    assert checks["on"]["push"]["branches"] == ["main"]
    assert checks["on"]["pull_request"] == {
        "branches": ["main"],
        "types": ["opened", "synchronize", "reopened", "labeled", "unlabeled"],
    }
    assert not (WORKFLOWS / "changelog.yml").exists()
    assert "concurrency" not in checks  # An unrelated label must not cancel a running check.
    jobs = checks["jobs"]
    assert set(jobs) == {"application", "container-smoke"}
    application = jobs["application"]
    assert application["if"] == (
        "github.event_name == 'pull_request' "
        "&& (!github.event.label || github.event.label.name == 'no-changelog')"
    )
    assert application["concurrency"]["cancel-in-progress"] == "true"
    assert "strategy" not in application
    commands = "\n".join(step.get("run", "") for step in application["steps"])
    assert "playwright" not in commands
    assert 'uv run python -m tools.ci.pr_checks "$RUNNER_TEMP/changed-paths"' in commands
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


def test_focused_checks_use_existing_unit_files_and_cover_shared_changes():
    always = ["tests/test_dockerignore.py"]
    assert (
        selected_tests({"docs/roadmap.md", "e2e/test_login.py", "tests/test_deleted.py"}) == always
    )
    assert selected_tests({"tests/test_icons.py"}) == [*always, "tests/test_icons.py"]
    assert "clients/tests/test_views.py" in selected_tests({"clients/views.py"})
    assert "tests/test_ci_workflows.py" in selected_tests({".github/workflows/checks.yml"})
    for path in ("clients/migrations/0001.py", "clients/permissions.py", "accounts/views.py"):
        assert set(selected_tests({path})) == {
            *always,
            "tests/test_admin_access.py",
            "tests/test_auth.py",
            "tests/test_history_guards.py",
        }


@pytest.mark.parametrize(
    ("event", "purpose", "ref", "commit", "allowed"),
    [
        ("schedule", "", "refs/heads/main", "", True),
        ("workflow_dispatch", "integration", "refs/heads/main", "abc", True),
        ("workflow_dispatch", "integration", "refs/heads/feature", "abc", False),
        ("workflow_dispatch", "integration", "refs/heads/main", "stale", False),
        ("workflow_dispatch", "high-risk", "refs/heads/feature", "abc", True),
        ("workflow_dispatch", "high-risk", "refs/tags/v1", "abc", False),
        ("workflow_dispatch", "release", "refs/heads/main", "abc", True),
        ("workflow_dispatch", "release", "refs/heads/feature", "abc", False),
    ],
)
def test_full_test_candidate(tmp_path, event, purpose, ref, commit, allowed):
    command = workflow("full-tests.yml")["jobs"]["candidate"]["steps"][0]["run"]
    result = subprocess.run(
        ["bash", "-e", "-c", command],
        env=dict(
            os.environ,
            GITHUB_EVENT_NAME=event,
            GITHUB_SHA="abc",
            GITHUB_REF=ref,
            PURPOSE=purpose,
            CANDIDATE=commit,
            GITHUB_STEP_SUMMARY=str(tmp_path / "summary"),
        ),
        capture_output=True,
        text=True,
    )
    assert (result.returncode == 0) == allowed, result.stderr


def test_full_tests_are_bounded_and_releases_have_an_independent_queue():
    full = workflow("full-tests.yml")
    assert set(full["on"]) == {"workflow_dispatch", "schedule"}
    assert full["on"]["schedule"] == [{"cron": "10 4 * * 2"}]
    assert full["on"]["workflow_dispatch"]["inputs"]["candidate"]["required"] == "true"
    assert full["concurrency"] == {
        "group": "full-tests-${{ inputs.purpose == 'release' && 'release' || 'integration' }}",
        "cancel-in-progress": "false",
    }
    for name in ("unit", "browser"):
        job = full["jobs"][name]
        assert job["needs"] == "candidate"
        assert int(job["strategy"]["max-parallel"]) <= 2
        commands = "\n".join(step.get("run", "") for step in job["steps"])
        assert commands.index("collectstatic") < commands.index("pytest")
