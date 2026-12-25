"""CLI and application boundary tests for the local demo."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from testforge.api.cli import app
from testforge.domain.models import ApiTestTask, ReviewDecision, WorkflowStatus
from testforge.service.application import ApiTestService

RUNNER = CliRunner()


def test_help_and_demo() -> None:
    """Help lists the command, and the demo stops at review."""
    help_result = RUNNER.invoke(app, ["--help"])
    assert help_result.exit_code == 0
    assert "generate-api-tests" in help_result.stdout
    result = RUNNER.invoke(app, ["generate-api-tests"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["status"] == "awaiting_review"
    for case in payload["review"]["cases"]:
        assert case["assertions"][0]["expected"] == 200
        assert case["title"].endswith("returns 200")
    assert "--resume approve" in result.stderr


@pytest.mark.parametrize(
    ("action", "status"), [("approve", "completed"), ("reject", "rejected")]
)
def test_resume_outputs_terminal_result(action: str, status: str) -> None:
    """The CLI reports the result after same-process approval or rejection."""
    result = RUNNER.invoke(app, ["generate-api-tests", "--resume", action])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["status"] == payload["result"]["status"] == status
    assert ("run_summary" in payload["result"]) == (action == "approve")


def test_edit_output_is_revalidated(tmp_path: Path) -> None:
    """Edited JSON cases appear in a new review request."""
    initial = RUNNER.invoke(app, ["generate-api-tests"])
    cases = json.loads(initial.stdout)["review"]["cases"]
    cases[0]["case_id"] = "edited"
    replacement = tmp_path / "cases.json"
    replacement.write_text(json.dumps(cases), encoding="utf-8")
    result = RUNNER.invoke(
        app,
        [
            "generate-api-tests",
            "--resume",
            "edit",
            "--edited-cases",
            str(replacement),
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["status"] == "awaiting_review"
    assert payload["review"]["cases"] == cases


@pytest.mark.parametrize(
    "options",
    [
        ["--objective", "Smoke"],
        ["--resume", "edit"],
        ["--resume", "unknown"],
    ],
)
def test_invalid_parameters(options: list[str]) -> None:
    """Invalid CLI options produce a usage error."""
    result = RUNNER.invoke(app, ["generate-api-tests", *options])
    assert result.exit_code == 2
    assert "Error" in result.output


def test_unsupported_scope_returns_structured_failure() -> None:
    """The CLI rejects a scope the offline stub cannot analyze."""
    result = RUNNER.invoke(
        app,
        [
            "generate-api-tests",
            "--objective",
            "Check users",
            "--scope",
            "/users",
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["status"] == "failed"
    assert payload["result"]["failure"] == {
        "stage": "analyze_project",
        "issues": [
            {
                "code": "unsupported_scope",
                "message": "Unsupported scope: /users",
            }
        ],
    }
    assert "review" not in payload


def test_service_keeps_review_and_result_on_the_task_thread() -> None:
    """The same service can inspect and resume a paused task."""
    service = ApiTestService()
    task = ApiTestTask(
        task_id="service-demo", objective="Check", scope=["/health"]
    )
    decision = ReviewDecision.model_validate({"action": "approve"})
    assert service.start(task) == WorkflowStatus.AWAITING_REVIEW
    assert service.result(task.task_id) is None
    assert service.pending_review(task.task_id) is not None
    with pytest.raises(ValueError, match="already exists"):
        service.start(task)
    with pytest.raises(ValueError, match="not awaiting review"):
        service.resume("other-task", decision)
    assert service.resume(task.task_id, decision) == WorkflowStatus.COMPLETED
    assert service.pending_review(task.task_id) is None
    assert service.result(task.task_id) is not None


_OPENAPI_FIXTURES = Path(__file__).parents[1] / "fixtures" / "openapi"


def test_openapi_cli_review_and_approval() -> None:
    """Report imported inventory during review and after local approval."""
    args = [
        "generate-api-tests",
        "--openapi",
        str(_OPENAPI_FIXTURES / "users-3.1.yaml"),
    ]
    reviewed = RUNNER.invoke(app, args)
    assert reviewed.exit_code == 0, reviewed.output
    payload = json.loads(reviewed.stdout)
    selected = ["GET /users", "POST /users"]
    assert payload["status"] == "awaiting_review"
    assert payload["project_profile"]["openapi"]["openapi_version"] == "3.1.0"
    assert [spec["endpoint_id"] for spec in payload["api_specs"]] == selected
    assert payload["review"]["test_plan"]["endpoint_ids"] == selected
    cases = payload["review"]["cases"]
    assert [case["assertions"][0]["expected"] for case in cases] == [200, 201]
    approved = RUNNER.invoke(app, [*args, "--resume", "approve"])
    assert approved.exit_code == 0, approved.output
    final = json.loads(approved.stdout)
    assert final["status"] == "completed"
    assert final["api_specs"] == payload["api_specs"]
    assert final["result"]["run_summary"]["passed"] == 2


@pytest.mark.parametrize(
    ("statuses", "expected", "qualifier"),
    [
        (["400", "204", "default"], 204, ""),
        (["2XX", "204", "201"], 201, ""),
        (["2XX", "400"], 200, " (representative of declared 2XX range)"),
        (["400", "default"], 200, " (placeholder; no 2xx response declared)"),
        ([], 200, " (placeholder; no 2xx response declared)"),
    ],
)
def test_import_review_status_selection(
    tmp_path, statuses, expected, qualifier
):
    """Review asserts a declared success status or explains a fallback."""
    operation = {}
    if statuses:
        operation["responses"] = {
            key: {"description": "Fixture"} for key in statuses
        }
    file = tmp_path / "status.json"
    file.write_text(
        json.dumps(
            {
                "openapi": "3.1.1",
                "info": {"title": "Status", "version": "1"},
                "paths": {"/check": {"get": operation}},
            }
        ),
        encoding="utf-8",
    )
    result = RUNNER.invoke(app, ["generate-api-tests", "--openapi", str(file)])
    assert result.exit_code == 0, result.output
    case = json.loads(result.stdout)["review"]["cases"][0]
    assert case["assertions"][0]["expected"] == expected
    assert case["title"] == f"GET /check returns {expected}{qualifier}"


def test_import_task_file_without_scope(tmp_path: Path) -> None:
    """OpenAPI task JSON may omit the scope without changing demo inputs."""
    task = tmp_path / "task.json"
    task.write_text(
        json.dumps({"task_id": "json-task", "objective": "Review status"}),
        encoding="utf-8",
    )
    result = RUNNER.invoke(
        app,
        [
            "generate-api-tests",
            "--openapi",
            str(_OPENAPI_FIXTURES / "status-3.0.json"),
            "--task-file",
            str(task),
        ],
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["task_id"] == "json-task"
    assert len(data["api_specs"]) == 2


@pytest.mark.parametrize(
    ("source", "options", "reason"),
    [
        ("missing.yaml", [], "Cannot read local file"),
        ("", [], "Expected a file path"),
        (
            "users-3.1.yaml",
            ["--scope", "/users2"],
            "Scope matched no API operations",
        ),
    ],
)
def test_openapi_analysis_failure_is_nonzero(source, options, reason) -> None:
    """Explicit import failures report analysis errors and never return a review."""
    file = str(_OPENAPI_FIXTURES / source) if source else ""
    result = RUNNER.invoke(
        app,
        [
            "generate-api-tests",
            "--openapi",
            file,
            *options,
            "--resume",
            "approve",
        ],
    )
    assert result.exit_code == 1, result.output
    payload = json.loads(result.stdout)
    assert payload["status"] == "failed"
    assert payload["result"]["failure"]["stage"] == "analyze_project"
    issue = payload["result"]["failure"]["issues"][0]
    assert issue["code"] == "openapi_import"
    assert reason in issue["message"]
    assert "review" not in payload and "api_specs" not in payload
    assert "stub://" not in result.stdout


@pytest.mark.parametrize("scope", ["", " /users", "/users ", "/users/*"])
def test_import_scope_is_checked_before_task_normalization(scope: str) -> None:
    """A blank or invalid explicit CLI scope is not treated as omitted."""
    result = RUNNER.invoke(
        app,
        [
            "generate-api-tests",
            "--openapi",
            str(_OPENAPI_FIXTURES / "users-3.1.yaml"),
            "--scope",
            scope,
        ],
    )
    assert result.exit_code == 2, result.output
    assert "scope/0" in result.output
    assert "Invalid path-template scope" in result.output
