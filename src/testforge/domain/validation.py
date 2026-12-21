"""Deterministic validation of generated and human-edited cases."""

from collections.abc import Sequence

from pydantic import ValidationError

from testforge.domain.models import ApiEndpoint, ApiTestCase, ValidationIssue


def validate_cases(
    candidates: Sequence[object], endpoints: Sequence[ApiEndpoint]
) -> list[ValidationIssue]:
    """Check schema, unique case IDs, endpoint identity, and provenance."""
    if not candidates:
        return [
            ValidationIssue(code="empty_cases", message="No cases provided")
        ]

    known = {endpoint.endpoint_id: endpoint for endpoint in endpoints}
    seen: set[str] = set()
    issues: list[ValidationIssue] = []
    for index, candidate in enumerate(candidates):
        try:
            case = ApiTestCase.model_validate(candidate)
        except ValidationError as error:
            for detail in error.errors(
                include_input=False, include_context=False
            ):
                location = ".".join(map(str, detail["loc"]))
                issues.append(
                    ValidationIssue(
                        code="invalid_case",
                        message=f"Case {index + 1} {location}: {detail['msg']}",
                    )
                )
            continue

        if case.case_id in seen:
            issues.append(
                ValidationIssue(
                    code="duplicate_case_id",
                    message="Case ID must be unique",
                    case_id=case.case_id,
                )
            )
        seen.add(case.case_id)

        endpoint = known.get(case.endpoint_id)
        if endpoint is None:
            issues.append(
                ValidationIssue(
                    code="unknown_endpoint",
                    message=f"Unknown endpoint: {case.endpoint_id}",
                    case_id=case.case_id,
                )
            )
        elif endpoint.source_ref != case.source_ref:
            issues.append(
                ValidationIssue(
                    code="source_mismatch",
                    message="Case source must match the endpoint source",
                    case_id=case.case_id,
                )
            )
    return issues
