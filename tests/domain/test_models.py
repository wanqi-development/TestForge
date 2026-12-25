"""Tests for the domain and JSON state boundary."""

import json

import pytest
from pydantic import ValidationError

from testforge.domain.models import (
    ApiEndpoint,
    ApiTestTask,
    ProjectProfile,
    WorkflowResult,
    WorkflowStatus,
)
from testforge.domain.openapi import OpenApiOperation, OpenApiSource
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


def test_openapi_metadata_round_trip() -> None:
    """OpenAPI details and pre-import endpoint data share a JSON contract."""
    endpoint = ApiEndpoint(
        endpoint_id="health", method="GET", path="/health", source_ref="stub"
    )
    assert endpoint.operation is None
    assert (
        ApiEndpoint.model_validate_json(endpoint.model_dump_json()) == endpoint
    )
    imported = endpoint.model_copy(
        update={
            "operation": OpenApiOperation(
                operation_id="listUsers", tags=["users"]
            ),
        }
    )
    assert (
        ApiEndpoint.model_validate_json(imported.model_dump_json()) == imported
    )
    profile = ProjectProfile(
        name="Users",
        source_ref="users.yaml",
        openapi=OpenApiSource(
            path="users.yaml",
            openapi_version="3.1.0",
            info_version="1.0",
        ),
    )
    assert (
        ProjectProfile.model_validate_json(profile.model_dump_json()) == profile
    )
