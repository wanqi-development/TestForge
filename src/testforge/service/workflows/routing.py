"""Deterministic graph transitions."""

from typing import Literal

from testforge.domain.models import ReviewAction, WorkflowStatus
from testforge.service.workflows.state import ApiTestState


def adapter_succeeded(state: ApiTestState) -> bool:
    """Return false when an adapter-backed node reported failure."""
    return state.get("status") != WorkflowStatus.FAILED


def after_validation(
    state: ApiTestState,
) -> Literal["generate_cases", "review_cases", "summarize_result"]:
    """Review valid cases, retry within budget, or summarize a block."""
    if state["retry_requested"]:
        return "generate_cases"
    if state["status"] == WorkflowStatus.AWAITING_REVIEW:
        return "review_cases"
    return "summarize_result"


def after_review(
    state: ApiTestState,
) -> Literal["validate_cases", "generate_code", "summarize_result"]:
    """Require approval before code generation and recheck every edit."""
    if WorkflowStatus(state["status"]).terminal:
        return "summarize_result"
    if state["review_decision"]["action"] == ReviewAction.EDIT:
        return "validate_cases"
    return "generate_code"


def after_static_check(
    state: ApiTestState,
) -> Literal["generate_code", "execute_tests", "summarize_result"]:
    """Execute only a checked suite, or retry within the code budget."""
    if WorkflowStatus(state["status"]).terminal:
        return "summarize_result"
    if state["retry_requested"]:
        return "generate_code"
    return "execute_tests"
