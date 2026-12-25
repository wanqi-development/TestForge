"""Application boundary for local API test tasks."""

from typing import cast

from langgraph.types import Command

from testforge.domain.models import (
    ApiTestTask,
    ReviewDecision,
    WorkflowResult,
    WorkflowStatus,
)
from testforge.service.openapi_analyzer import OpenApiProjectAnalyzer
from testforge.service.workflows.nodes import WorkflowAdapters
from testforge.service.workflows.runtime import (
    ApiTestRuntime,
    compile_api_test_graph,
    task_config,
)
from testforge.service.workflows.state import ApiTestInput, JsonObject


class ApiTestService:
    """Manage a local runtime without exposing its graph API."""

    def __init__(self, runtime: ApiTestRuntime | None = None) -> None:
        self._runtime = compile_api_test_graph() if runtime is None else runtime

    @classmethod
    def for_openapi(cls, source: str) -> "ApiTestService":
        """Build an offline runtime with a single local document analyzer."""
        adapters = WorkflowAdapters(project=OpenApiProjectAnalyzer(source))
        return cls(compile_api_test_graph(adapters))

    def analysis(self, task_id: str) -> JsonObject:
        """Read the JSON-only profile and endpoint inventory, if available."""
        values = self._runtime.get_state(task_config(task_id)).values
        if "project_profile" not in values:
            return {}
        return {
            "project_profile": values["project_profile"],
            "api_specs": values["api_specs"],
        }

    def start(self, task: ApiTestTask) -> WorkflowStatus:
        """Start a new task and return its current status."""
        config = task_config(task.task_id)
        if self._runtime.get_state(config).values:
            raise ValueError("Task ID already exists in this runtime")
        payload = cast(ApiTestInput, task.model_dump(mode="json"))
        return WorkflowStatus(self._runtime.invoke(payload, config)["status"])

    def pending_review(self, task_id: str) -> JsonObject | None:
        """Read the review request if the task is paused."""
        snapshot = self._runtime.get_state(task_config(task_id))
        for task in snapshot.tasks:
            for request in task.interrupts:
                return cast(JsonObject, request.value)
        return None

    def resume(self, task_id: str, decision: ReviewDecision) -> WorkflowStatus:
        """Apply the decision to an existing review checkpoint."""
        if self.pending_review(task_id) is None:
            raise ValueError("Task is not awaiting review")
        output = self._runtime.invoke(
            Command(resume=decision.model_dump(mode="json")),
            task_config(task_id),
        )
        return WorkflowStatus(output["status"])

    def result(self, task_id: str) -> WorkflowResult | None:
        """Read a terminal result if available."""
        result = self._runtime.get_state(task_config(task_id)).values.get(
            "result"
        )
        return (
            WorkflowResult.model_validate(result)
            if result is not None
            else None
        )
