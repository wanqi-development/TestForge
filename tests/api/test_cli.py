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
    assert json.loads(result.stdout)["status"] == "awaiting_review"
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
