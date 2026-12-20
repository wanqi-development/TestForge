"""Tests for the domain and JSON state boundary."""

import json

import pytest
from pydantic import ValidationError

from testforge.domain.models import ApiTestTask, WorkflowResult, WorkflowStatus
from testforge.service.workflows.state import ApiTestState


def test_valid_task_and_json_state() -> None:
    """A task and its state round-trip through ordinary JSON."""
    task = ApiTestTask(task_id="demo", objective=" Smoke ", scope=["/health"])
    state: ApiTestState = {
        "task_id": task.task_id,
        "objective": task.objective,
        "scope": task.scope,
        "case_retry_limit": task.case_retry_limit,
        "code_retry_limit": task.code_retry_limit,
        "status": WorkflowStatus.AWAITING_REVIEW,
        "generated_files": ["stub://demo/tests"],
    }
    assert task.objective == "Smoke"
    assert json.loads(json.dumps(state)) == state


@pytest.mark.parametrize(
    "override",
    [
        {"task_id": " "},
        {"objective": ""},
        {"scope": []},
        {"case_retry_limit": -1},
        {"code_retry_limit": True},
    ],
)
def test_invalid_task(override: dict[str, object]) -> None:
    """Tasks reject empty required fields and invalid retry limits."""
    task = {"task_id": "demo", "objective": "Smoke", "scope": ["/health"]}
    with pytest.raises(ValidationError):
        ApiTestTask.model_validate(task | override)


def test_terminal_statuses() -> None:
    """Only terminal lifecycle values may be represented as results."""
    assert {status.value for status in WorkflowStatus if status.terminal} == {
        "completed",
        "rejected",
        "blocked",
        "failed",
    }
    with pytest.raises(ValidationError, match="terminal status"):
        WorkflowResult(task_id="demo", status=WorkflowStatus.AWAITING_REVIEW)
