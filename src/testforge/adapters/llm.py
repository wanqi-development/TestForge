"""Structured generation boundary and deterministic offline stub."""

import re
from collections.abc import Sequence
from typing import Protocol

from testforge.adapters.artifacts import GeneratedSuite
from testforge.domain import models


class TestGenerator(Protocol):
    """Produce structured plans, cases and inert suite descriptors."""

    def plan(
        self,
        task: models.ApiTestTask,
        profile: models.ProjectProfile,
        endpoints: Sequence[models.ApiEndpoint],
    ) -> models.TestPlan:
        """Select endpoints for the task objective."""

    def cases(
        self, plan: models.TestPlan, endpoints: Sequence[models.ApiEndpoint]
    ) -> list[models.ApiTestCase]:
        """Propose cases that require deterministic validation."""

    def code(self, cases: Sequence[models.ApiTestCase]) -> GeneratedSuite:
        """Produce a descriptor, not runnable source."""


def _expected_status(endpoint: models.ApiEndpoint) -> tuple[int, str]:
    """Prefer an exact imported success status over range or fallback."""
    if endpoint.operation is None:
        return 200, ""
    statuses = endpoint.operation.responses
    exact = min(
        (int(code) for code in statuses if re.fullmatch(r"2[0-9]{2}", code)),
        default=None,
    )
    if exact is not None:
        return exact, ""
    if "2XX" in statuses:
        return 200, " (representative of declared 2XX range)"
    return 200, " (placeholder; no 2xx response declared)"


class StubTestGenerator:
    """Generate one offline status-code case per selected endpoint."""

    def plan(
        self,
        task: models.ApiTestTask,
        profile: models.ProjectProfile,  # pylint: disable=unused-argument
        endpoints: Sequence[models.ApiEndpoint],
    ) -> models.TestPlan:
        """Include all fixture endpoints in the plan."""
        return models.TestPlan(
            objective=task.objective,
            endpoint_ids=[endpoint.endpoint_id for endpoint in endpoints],
        )

    def cases(
        self, plan: models.TestPlan, endpoints: Sequence[models.ApiEndpoint]
    ) -> list[models.ApiTestCase]:
        """Use declared success statuses when importing an OpenAPI document."""
        cases = []
        for endpoint in endpoints:
            if endpoint.endpoint_id not in plan.endpoint_ids:
                continue
            expected, note = _expected_status(endpoint)
            label = (
                f"{endpoint.method} {endpoint.path} returns {expected}{note}"
            )
            cases.append(
                models.ApiTestCase(
                    case_id=f"{endpoint.endpoint_id}-status",
                    title=label,
                    endpoint_id=endpoint.endpoint_id,
                    source_ref=endpoint.source_ref,
                    assertions=[
                        models.ResponseAssertion(
                            kind="status_code", expected=expected
                        )
                    ],
                )
            )
        return cases

    def code(self, cases: Sequence[models.ApiTestCase]) -> GeneratedSuite:
        """Represent a suite only by its approved case IDs."""
        return GeneratedSuite(tuple(case.case_id for case in cases))
