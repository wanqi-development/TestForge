"""Graph channels and their JSON-only input and result boundaries."""

from typing import NotRequired, TypedDict

from pydantic import JsonValue

type JsonObject = dict[str, JsonValue]


class ApiTestInput(TypedDict):
    """Validated caller input, including configured retry ceilings."""

    task_id: str
    objective: str
    scope: list[str]
    case_retry_limit: NotRequired[int]
    code_retry_limit: NotRequired[int]


class ApiTestOutput(TypedDict):
    """Public result channels; result exists only after completion."""

    task_id: str
    status: str
    result: NotRequired[JsonObject]


class ApiTestPatch(TypedDict, total=False):
    """Last write wins; nodes explicitly replace lists and append errors.

    Nested models are stored in JSON mode. Artifacts and runs use references
    only, and adapter instances never become part of a checkpoint.
    """

    project_profile: JsonObject
    api_specs: list[JsonObject]
    test_plan: JsonObject
    cases: list[JsonObject]
    review_decision: JsonObject
    generated_files: list[str]
    run_ref: str
    run_summary: JsonObject
    status: str
    case_retries: int
    code_retries: int
    errors: list[JsonObject]
    failure_stage: str
    retry_requested: bool
    result: JsonObject


class ApiTestState(ApiTestInput, ApiTestPatch):
    """Full checkpoint schema with input fields and optional node channels."""
