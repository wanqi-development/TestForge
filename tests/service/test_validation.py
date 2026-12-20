"""Tests for generated and edited case validation."""

import pytest
from pydantic import ValidationError

from testforge.domain.models import ApiEndpoint, ReviewDecision
from testforge.domain.validation import validate_cases

ENDPOINT = ApiEndpoint(
    endpoint_id="health",
    method="GET",
    path="/health",
    source_ref="stub://health",
)
CASE = {
    "case_id": "smoke",
    "title": "Health responds",
    "endpoint_id": "health",
    "source_ref": "stub://health",
    "assertions": [{"kind": "status_code", "expected": 200}],
}


def test_case_identity_and_assertion_shape() -> None:
    """The deterministic validator returns actionable issue codes."""
    assert not validate_cases([CASE], [ENDPOINT])
    assert {
        issue.code
        for issue in validate_cases(
            [
                CASE,
                CASE | {"source_ref": "other"},
                CASE | {"case_id": "other", "endpoint_id": "missing"},
                CASE | {"assertions": []},
                CASE
                | {"assertions": [{"kind": "status_code", "expected": True}]},
            ],
            [ENDPOINT],
        )
    } == {
        "duplicate_case_id",
        "source_mismatch",
        "unknown_endpoint",
        "invalid_case",
    }


def test_edited_cases_need_reference_validation() -> None:
    """A schema-valid edit can still refer to an unknown endpoint."""
    decision = ReviewDecision.model_validate(
        {"action": "edit", "edited_cases": [CASE | {"endpoint_id": "missing"}]}
    )
    assert decision.edited_cases is not None
    issues = validate_cases(decision.edited_cases, [ENDPOINT])
    assert [issue.code for issue in issues] == ["unknown_endpoint"]


@pytest.mark.parametrize(
    "decision", [{"action": "edit"}, {"action": "approve", "edited_cases": []}]
)
def test_invalid_review_payload(decision: dict[str, object]) -> None:
    """The decision shape must be consistent with its action."""
    with pytest.raises(ValidationError):
        ReviewDecision.model_validate(decision)
