"""Integration tests for the API testing workflow and checkpoint routes."""

import json
from collections.abc import Sequence

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from testforge.adapters.artifacts import GeneratedSuite
from testforge.adapters.llm import StubTestGenerator
from testforge.domain.models import ApiEndpoint, ApiTestCase
from testforge.domain.models import TestPlan as ApiPlan
from testforge.service.openapi_analyzer import OpenApiProjectAnalyzer
from testforge.service.workflows.nodes import WorkflowAdapters
from testforge.service.workflows.runtime import (
    compile_api_test_graph,
    task_config,
)
from testforge.service.workflows.state import ApiTestInput

TASK: ApiTestInput = {
    "task_id": "demo",
    "objective": "Check health",
    "scope": ["/health"],
    "case_retry_limit": 1,
    "code_retry_limit": 1,
}


def test_compile_pause_and_approve() -> None:
    """Pause before artifacts, then resume on the same checkpoint thread."""
    saver = InMemorySaver()
    graph = compile_api_test_graph(checkpointer=saver)
    config = task_config(TASK["task_id"])
    initial = graph.invoke(TASK, config)
    assert initial["status"] == "awaiting_review"
    request = initial["__interrupt__"][0].value
    assert request["test_plan"]["endpoint_ids"] == ["health"]
    assert request["cases"][0]["endpoint_id"] == "health"
    state = graph.get_state(config).values
    assert state["generated_files"] == [] and "run_ref" not in state
    assert json.loads(json.dumps(state)) == state

    output = graph.invoke(Command(resume={"action": "approve"}), config)
    result = output["result"]
    assert output["status"] == "completed"
    assert result["generated_files"] == ["stub://artifact/demo/0"]
    assert result["run_summary"] == {
        "run_ref": "stub://run/demo",
        "passed": 1,
        "failed": 0,
    }
    assert not graph.get_state(config).next


def test_unsupported_scope_fails_before_planning_or_execution() -> None:
    """An unsupported scope terminates during analysis without a plan or run."""
    graph = compile_api_test_graph()
    task = TASK | {"task_id": "unsupported-scope", "scope": ["/users"]}
    config = task_config(task["task_id"])

    output = graph.invoke(task, config)

    assert output["status"] == "failed"
    assert output["result"]["failure"] == {
        "stage": "analyze_project",
        "issues": [
            {
                "code": "unsupported_scope",
                "message": "Unsupported scope: /users",
            }
        ],
    }
    state = graph.get_state(config).values
    assert "project_profile" not in state
    assert "api_specs" not in state
    assert "test_plan" not in state
    assert "cases" not in state
    assert "generated_files" not in state
    assert "run_ref" not in state
    assert not graph.get_state(config).next


def test_edit_revalidates_and_requires_a_fresh_approval() -> None:
    """A valid edit returns to review, and execution uses the edited IDs."""
    graph = compile_api_test_graph()
    config = task_config(TASK["task_id"])
    first = graph.invoke(TASK, config)["__interrupt__"][0]
    cases = [first.value["cases"][0] | {"case_id": "edited"}]
    edited = graph.invoke(
        Command(resume={"action": "edit", "edited_cases": cases}), config
    )
    assert edited["status"] == "awaiting_review"
    assert edited["__interrupt__"][0].value["cases"] == cases
    assert not graph.get_state(config).values["generated_files"]
    completed = graph.invoke(Command(resume={"action": "approve"}), config)
    assert completed["status"] == "completed"


def test_invalid_edit_is_revalidated_and_blocked_without_budget() -> None:
    """An unknown endpoint in an edit never reaches code generation."""
    graph = compile_api_test_graph()
    config = task_config(TASK["task_id"])
    first = graph.invoke(TASK | {"case_retry_limit": 0}, config)[
        "__interrupt__"
    ][0]
    cases = [first.value["cases"][0] | {"endpoint_id": "unknown"}]
    output = graph.invoke(
        Command(resume={"action": "edit", "edited_cases": cases}), config
    )
    assert output["status"] == "blocked"
    failure = output["result"]["failure"]
    assert failure["stage"] == "validate_cases"
    assert failure["issues"][0]["code"] == "unknown_endpoint"
    assert not output["result"]["generated_files"]


def test_reject_does_not_generate_or_run() -> None:
    """Rejection is terminal and leaves artifact and run channels empty."""
    graph = compile_api_test_graph()
    config = task_config(TASK["task_id"])
    graph.invoke(TASK, config)
    output = graph.invoke(Command(resume={"action": "reject"}), config)
    assert output["result"] == {
        "task_id": "demo",
        "status": "rejected",
        "generated_files": [],
    }
    assert "run_ref" not in graph.get_state(config).values


class InvalidCases(StubTestGenerator):
    """Always propose an empty case set."""

    def cases(
        self, plan: ApiPlan, endpoints: Sequence[ApiEndpoint]
    ) -> list[ApiTestCase]:
        """Exercise the case validation retry path."""
        return []


class InvalidSuite(StubTestGenerator):
    """Always generate a descriptor that disagrees with approved IDs."""

    def code(self, cases: Sequence[ApiTestCase]) -> GeneratedSuite:
        """Exercise the static check retry path."""
        return GeneratedSuite(("mismatch",))


@pytest.mark.parametrize("limit", [0, 2, 10])
def test_case_retry_budget(limit: int) -> None:
    """Allow exactly the configured number of retries, then block."""
    graph = compile_api_test_graph(WorkflowAdapters(generator=InvalidCases()))
    config = task_config(TASK["task_id"])
    output = graph.invoke(TASK | {"case_retry_limit": limit}, config)
    assert output["status"] == "blocked"
    assert graph.get_state(config).values["case_retries"] == limit
    assert len(output["result"]["failure"]["issues"]) == limit + 1


def test_code_retry_budget() -> None:
    """Fail at the code retry ceiling without attempting execution."""
    graph = compile_api_test_graph(WorkflowAdapters(generator=InvalidSuite()))
    config = task_config(TASK["task_id"])
    graph.invoke(TASK, config)
    output = graph.invoke(Command(resume={"action": "approve"}), config)
    assert output["status"] == "failed"
    state = graph.get_state(config).values
    assert state["code_retries"] == TASK["code_retry_limit"]
    assert state["case_retries"] == 0 and "run_ref" not in state
    assert len(output["result"]["failure"]["issues"]) == 2


class BrokenGenerator(StubTestGenerator):
    """Raise an adapter error before review."""

    def cases(
        self, plan: ApiPlan, endpoints: Sequence[ApiEndpoint]
    ) -> list[ApiTestCase]:
        """Exercise the structured adapter failure route."""
        raise RuntimeError("private adapter detail")


def test_adapter_failure_is_structured() -> None:
    """Expose the failed stage without copying raw adapter diagnostics."""
    graph = compile_api_test_graph(
        WorkflowAdapters(generator=BrokenGenerator())
    )
    output = graph.invoke(TASK, task_config(TASK["task_id"]))
    failure = output["result"]["failure"]
    assert failure["stage"] == "generate_cases"
    assert failure["issues"][0]["code"] == "adapter_error"
    assert "private adapter detail" not in json.dumps(output)


def test_import_checkpoint_and_resume_only_use_selected_endpoints(tmp_path):
    """A successful review uses the same runtime inventory without rereading."""
    source = tmp_path / "local.json"
    operation = {"responses": {"200": {"description": "OK"}}}
    source.write_text(
        json.dumps(
            {
                "openapi": "3.1.0",
                "info": {"title": "Local", "version": "1"},
                "paths": {
                    "/users": {"get": operation, "post": operation},
                    "/health": {"get": operation},
                },
            }
        ),
        encoding="utf-8",
    )
    graph = compile_api_test_graph(
        WorkflowAdapters(project=OpenApiProjectAnalyzer(str(source)))
    )
    config = task_config(TASK["task_id"])
    output = graph.invoke(TASK | {"scope": ["/users"]}, config)
    assert output["status"] == "awaiting_review"
    expected = ["GET /users", "POST /users"]
    request = output["__interrupt__"][0].value
    assert request["test_plan"]["endpoint_ids"] == expected
    assert [case["endpoint_id"] for case in request["cases"]] == expected
    state = graph.get_state(config).values
    assert [spec["endpoint_id"] for spec in state["api_specs"]] == expected
    assert json.loads(json.dumps(state)) == state
    source.unlink()
    complete = graph.invoke(Command(resume={"action": "approve"}), config)
    assert complete["status"] == "completed"
    assert complete["result"]["run_summary"]["passed"] == 2
    assert graph.get_state(config).values["api_specs"] == state["api_specs"]


def test_import_failure_does_not_call_generator(tmp_path, monkeypatch):
    """An analysis failure takes the terminal branch without downstream work."""
    calls = []

    def unexpected(*_args, **_kwargs):
        calls.append("plan")
        pytest.fail("Unexpected downstream work")

    monkeypatch.setattr(StubTestGenerator, "plan", unexpected)
    graph = compile_api_test_graph(
        WorkflowAdapters(
            project=OpenApiProjectAnalyzer(str(tmp_path / "missing.json"))
        )
    )
    config = task_config(TASK["task_id"])
    output = graph.invoke(TASK, config)
    assert output["status"] == "failed" and "__interrupt__" not in output
    failure = output["result"]["failure"]
    assert failure["stage"] == "analyze_project"
    assert "missing.json" in failure["issues"][0]["message"]
    assert not calls
    state = graph.get_state(config).values
    assert (
        not {"api_specs", "test_plan", "cases", "generated_files", "run_ref"}
        & state.keys()
    )
    assert not graph.get_state(config).next
