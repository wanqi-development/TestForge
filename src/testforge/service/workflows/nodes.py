"""State patches for the offline API testing graph."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import wraps

from langgraph.types import interrupt
from pydantic import ValidationError

from testforge.adapters import artifacts, execution, llm, project
from testforge.domain import models, validation
from testforge.domain.openapi import OpenApiImportError
from testforge.service.workflows.state import ApiTestPatch, ApiTestState


@dataclass(frozen=True)
class WorkflowAdapters:
    """Injected ports with offline defaults, outside checkpoint state."""

    project: project.ProjectAnalyzer = field(
        default_factory=project.StubProjectAnalyzer
    )
    generator: llm.TestGenerator = field(default_factory=llm.StubTestGenerator)
    artifacts: artifacts.ArtifactStore = field(
        default_factory=artifacts.MemoryArtifactStore
    )
    executor: execution.TestExecutor = field(
        default_factory=execution.StubTestExecutor
    )


def _record_issues(
    state: ApiTestState, stage: str, issues: Sequence[models.ValidationIssue]
) -> ApiTestPatch:
    return {
        "failure_stage": stage,
        "errors": [
            *state.get("errors", []),
            *(issue.model_dump(mode="json") for issue in issues),
        ],
    }


def _failure(
    state: ApiTestState, stage: str, code: str, message: str
) -> ApiTestPatch:
    return _record_issues(
        state, stage, [models.ValidationIssue(code=code, message=message)]
    ) | {"status": models.WorkflowStatus.FAILED.value}


def _adapter_node[Owner](
    method: Callable[[Owner, ApiTestState], ApiTestPatch],
) -> Callable[[Owner, ApiTestState], ApiTestPatch]:
    # Only adapter-backed nodes use this boundary; never wrap interrupt().
    @wraps(method)
    def guarded(owner: Owner, state: ApiTestState) -> ApiTestPatch:
        try:
            return method(owner, state)
        except OpenApiImportError as error:
            return _failure(
                state, method.__name__, "openapi_import", str(error)
            )
        except Exception as error:  # pylint: disable=broad-exception-caught
            if isinstance(error, project.UnsupportedScopeError):
                return _failure(
                    state,
                    method.__name__,
                    "unsupported_scope",
                    str(error),
                )
            return _failure(
                state,
                method.__name__,
                "adapter_error",
                f"Adapter or contract failed: {type(error).__name__}",
            )

    return guarded


def _task(state: ApiTestState) -> models.ApiTestTask:
    data = {
        "task_id": state["task_id"],
        "objective": state["objective"],
        "scope": state["scope"],
    }
    for key in ("case_retry_limit", "code_retry_limit"):
        if key in state:
            data[key] = state[key]
    return models.ApiTestTask.model_validate(data)


def _endpoints(state: ApiTestState) -> list[models.ApiEndpoint]:
    return [
        models.ApiEndpoint.model_validate(data) for data in state["api_specs"]
    ]


def _cases(state: ApiTestState) -> list[models.ApiTestCase]:
    return [models.ApiTestCase.model_validate(data) for data in state["cases"]]


def _retry(
    state: ApiTestState,
    stage: str,
    issues: list[models.ValidationIssue],
) -> ApiTestPatch:
    patch = _record_issues(state, stage, issues)
    case_retry = stage == "validate_cases"
    count = state["case_retries"] if case_retry else state["code_retries"]
    task = _task(state)
    limit = task.case_retry_limit if case_retry else task.code_retry_limit
    if count >= limit:
        status = (
            models.WorkflowStatus.BLOCKED.value
            if case_retry
            else models.WorkflowStatus.FAILED.value
        )
        return patch | {"status": status, "retry_requested": False}
    patch["retry_requested"] = True
    patch["status"] = models.WorkflowStatus.RUNNING.value
    if case_retry:
        patch["case_retries"] = count + 1
    else:
        patch["code_retries"] = count + 1
    return patch


class WorkflowNodes:
    """Implement one stage per node, without performing real execution."""

    def __init__(self, adapters: WorkflowAdapters) -> None:
        self._adapters = adapters

    @_adapter_node
    def analyze_project(self, state: ApiTestState) -> ApiTestPatch:
        """Validate the input and obtain structured project metadata."""
        task = _task(state)
        profile, endpoints = self._adapters.project.analyze(task)
        return {
            "project_profile": profile.model_dump(
                mode="json", exclude_none=True
            ),
            "api_specs": [
                endpoint.model_dump(mode="json", exclude_none=True)
                for endpoint in endpoints
            ],
            "status": models.WorkflowStatus.RUNNING.value,
            "case_retries": 0,
            "code_retries": 0,
            "errors": [],
            "generated_files": [],
        }

    @_adapter_node
    def plan_tests(self, state: ApiTestState) -> ApiTestPatch:
        """Ask the generator for a structured plan."""
        task = _task(state)
        profile = models.ProjectProfile.model_validate(state["project_profile"])
        plan = self._adapters.generator.plan(task, profile, _endpoints(state))
        return {"test_plan": plan.model_dump(mode="json")}

    @_adapter_node
    def generate_cases(self, state: ApiTestState) -> ApiTestPatch:
        """Ask the generator for case candidates."""
        plan = models.TestPlan.model_validate(state["test_plan"])
        candidates = self._adapters.generator.cases(plan, _endpoints(state))
        return {"cases": [case.model_dump(mode="json") for case in candidates]}

    @_adapter_node
    def generate_code(self, state: ApiTestState) -> ApiTestPatch:
        """Store an inert descriptor after approval."""
        suite = self._adapters.generator.code(_cases(state))
        reference = self._adapters.artifacts.put(
            state["task_id"], state["code_retries"], suite
        )
        return {"generated_files": [reference]}

    @_adapter_node
    def static_check(self, state: ApiTestState) -> ApiTestPatch:
        """Compare the descriptor to the approved cases without running it."""
        suite = self._adapters.artifacts.get(state["generated_files"][0])
        approved_ids = tuple(case.case_id for case in _cases(state))
        if suite.case_ids != approved_ids:
            return _retry(
                state,
                "static_check",
                [
                    models.ValidationIssue(
                        code="suite_mismatch",
                        message="Suite does not match approved case IDs",
                    )
                ],
            )
        return {"retry_requested": False}

    @_adapter_node
    def execute_tests(self, state: ApiTestState) -> ApiTestPatch:
        """Obtain a simulated run summary from the injected executor."""
        suite = self._adapters.artifacts.get(state["generated_files"][0])
        summary = self._adapters.executor.execute(state["task_id"], suite)
        patch: ApiTestPatch = {
            "run_ref": summary.run_ref,
            "run_summary": summary.model_dump(mode="json"),
        }
        if summary.failed:
            return patch | _failure(
                state,
                "execute_tests",
                "tests_failed",
                "The run reported failures",
            )
        return patch | {"status": models.WorkflowStatus.COMPLETED.value}


def validate_cases(state: ApiTestState) -> ApiTestPatch:
    """Validate generated or edited cases before a fresh review."""
    plan = models.TestPlan.model_validate(state["test_plan"])
    endpoints = [
        item
        for item in _endpoints(state)
        if item.endpoint_id in plan.endpoint_ids
    ]
    issues = validation.validate_cases(state["cases"], endpoints)
    if issues:
        return _retry(state, "validate_cases", issues)
    return {
        "status": models.WorkflowStatus.AWAITING_REVIEW.value,
        "retry_requested": False,
    }


def review_cases(state: ApiTestState) -> ApiTestPatch:
    """Pause without side effects and apply an explicit human decision."""
    response = interrupt(
        {
            "task_id": state["task_id"],
            "status": models.WorkflowStatus.AWAITING_REVIEW.value,
            "test_plan": state["test_plan"],
            "cases": state["cases"],
        }
    )
    try:
        decision = models.ReviewDecision.model_validate(response)
    except ValidationError:
        return _failure(
            state, "review_cases", "invalid_review", "Invalid review decision"
        )
    patch: ApiTestPatch = {"review_decision": decision.model_dump(mode="json")}
    if decision.action == models.ReviewAction.REJECT:
        patch["status"] = models.WorkflowStatus.REJECTED.value
    else:
        patch["status"] = models.WorkflowStatus.RUNNING.value
        if decision.edited_cases is not None:
            patch["cases"] = [
                case.model_dump(mode="json") for case in decision.edited_cases
            ]
    return patch


def summarize_result(state: ApiTestState) -> ApiTestPatch:
    """Serialize the terminal result without including artifact contents."""
    failure = None
    status = models.WorkflowStatus(state["status"])
    if status in {
        models.WorkflowStatus.BLOCKED.value,
        models.WorkflowStatus.FAILED.value,
    }:
        failure = models.FailureSummary(
            stage=state["failure_stage"],
            issues=[
                models.ValidationIssue.model_validate(issue)
                for issue in state["errors"]
            ],
        )
    summary = state.get("run_summary")
    result = models.WorkflowResult(
        task_id=state["task_id"],
        status=status,
        generated_files=state.get("generated_files", []),
        run_summary=models.ExecutionSummary.model_validate(summary)
        if summary
        else None,
        failure=failure,
    )
    return {"result": result.model_dump(mode="json", exclude_none=True)}
