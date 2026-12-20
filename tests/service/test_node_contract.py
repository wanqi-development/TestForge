"""Focused tests for node defaults and checkpoint patches."""

import json

from testforge.service.workflows.nodes import (
    WorkflowAdapters,
    WorkflowNodes,
    validate_cases,
)
from testforge.service.workflows.state import ApiTestState


def test_validation_uses_default_retry_budget() -> None:
    """A minimal task increments its retry count and then blocks."""
    state: ApiTestState = {
        "task_id": "node-demo",
        "objective": "Smoke",
        "scope": ["/health"],
        "case_retries": 1,
        "cases": [],
        "test_plan": {"objective": "Smoke", "endpoint_ids": []},
        "api_specs": [],
    }
    state["test_plan"]["endpoint_ids"] = ["health"]
    retry = validate_cases(state)
    assert retry["status"] == "running"
    assert retry["case_retries"] == 2
    state.update(retry)
    blocked = validate_cases(state)
    assert blocked["status"] == "blocked"
    assert not blocked["retry_requested"]
    assert [issue["code"] for issue in blocked["errors"]] == ["empty_cases"] * 2


def test_analyze_project_initializes_checkpoint_channels() -> None:
    """The initial patch carries fixture metadata and no runtime objects."""
    state: ApiTestState = {
        "task_id": "node-demo",
        "objective": "Smoke",
        "scope": ["/health"],
    }
    update = WorkflowNodes(WorkflowAdapters()).analyze_project(state)
    assert update["status"] == "running"
    assert update["api_specs"][0]["endpoint_id"] == "health"
    assert update["case_retries"] == update["code_retries"] == 0
    assert not update["generated_files"] and "run_ref" not in update
    assert json.loads(json.dumps(update)) == update
