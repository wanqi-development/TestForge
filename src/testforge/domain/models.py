"""Validated, JSON-compatible contracts for the API testing workflow."""

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    model_validator,
)

from testforge.domain.openapi import OpenApiOperation, OpenApiSource

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
RetryLimit = Annotated[int, Field(strict=True, ge=0, le=10)]
Count = Annotated[int, Field(strict=True, ge=0)]


class WorkflowStatus(StrEnum):
    """Lifecycle visible to workflow callers."""

    RUNNING = "running"
    AWAITING_REVIEW = "awaiting_review"
    COMPLETED = "completed"
    REJECTED = "rejected"
    BLOCKED = "blocked"
    FAILED = "failed"

    @property
    def terminal(self) -> bool:
        """Return whether this status ends the workflow."""
        return self not in {self.RUNNING, self.AWAITING_REVIEW}


class ReviewAction(StrEnum):
    """Supported human decisions."""

    APPROVE = "approve"
    EDIT = "edit"
    REJECT = "reject"


class Priority(StrEnum):
    """Relative value of a generated case."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class _Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ApiTestTask(_Contract):
    """Caller input; zero retries means one generation attempt."""

    task_id: Text
    objective: Text
    scope: list[Text] = Field(min_length=1)
    case_retry_limit: RetryLimit = 2
    code_retry_limit: RetryLimit = 2


class ApiEndpoint(_Contract):
    """Symbolic API reference; never used as a network destination."""

    endpoint_id: Text
    method: Literal[
        "GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE"
    ]
    path: Annotated[Text, Field(pattern=r"^/[^/]|^/$")]
    source_ref: Text
    operation: OpenApiOperation | None = None


class ProjectProfile(_Contract):
    """Structured project metadata produced by an analysis adapter."""

    name: Text
    source_ref: Text
    openapi: OpenApiSource | None = None


class TestPlan(_Contract):  # pylint: disable=too-few-public-methods
    """Objective and endpoints selected for test generation."""

    objective: Text
    endpoint_ids: list[Text] = Field(min_length=1)


class ResponseAssertion(_Contract):
    """Expected response status or field equality."""

    kind: Literal["status_code", "json_equals"]
    expected: JsonValue
    path: Text | None = None

    @model_validator(mode="after")
    def validate_shape(self) -> Self:
        """Validate the operands required by the assertion kind."""
        if self.kind == "status_code" and (
            type(self.expected) is not int
            or not 100 <= self.expected <= 599
            or self.path is not None
        ):
            raise ValueError(
                "status_code requires an integer 100–599 and no path"
            )
        if self.kind == "json_equals" and self.path is None:
            raise ValueError("json_equals requires a field path")
        return self


class ApiTestCase(_Contract):
    """A test scenario tied to an endpoint and its source."""

    case_id: Text
    title: Text
    endpoint_id: Text
    source_ref: Text
    priority: Priority = Priority.MEDIUM
    assertions: list[ResponseAssertion] = Field(min_length=1)


class ReviewDecision(_Contract):
    """Review response; edit replaces the entire proposed case list."""

    action: ReviewAction
    edited_cases: list[ApiTestCase] | None = None
    reason: Text | None = None

    @model_validator(mode="after")
    def validate_edit(self) -> Self:
        """Require case replacements only when the action is edit."""
        if self.action == ReviewAction.EDIT:
            if self.edited_cases is None:
                raise ValueError("edit requires edited_cases")
        elif self.edited_cases is not None:
            raise ValueError("edited_cases is only allowed for edit")
        return self


class ValidationIssue(_Contract):
    """Machine-readable issue with optional case attribution."""

    code: Text
    message: Text
    case_id: Text | None = None


class ExecutionSummary(_Contract):
    """Counts and a run reference, without log payloads."""

    run_ref: Text
    passed: Count = 0
    failed: Count = 0


class FailureSummary(_Contract):
    """A failed or blocked stage with structured errors."""

    stage: Text
    issues: list[ValidationIssue] = Field(min_length=1)


class WorkflowResult(_Contract):
    """Terminal result with references rather than file contents."""

    task_id: Text
    status: WorkflowStatus
    generated_files: list[Text] = Field(default_factory=list)
    run_summary: ExecutionSummary | None = None
    failure: FailureSummary | None = None

    @model_validator(mode="after")
    def require_terminal_status(self) -> Self:
        """Prevent a checkpoint from being mistaken for a result."""
        if not self.status.terminal:
            raise ValueError("workflow result requires a terminal status")
        return self
