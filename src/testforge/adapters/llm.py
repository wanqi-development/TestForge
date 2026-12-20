"""Structured generation boundary and deterministic offline stub."""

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


class StubTestGenerator:
    """Generate one status-code case per selected fixture endpoint."""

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
        """Return cases with a 200 status-code assertion."""
        return [
            models.ApiTestCase(
                case_id=f"{endpoint.endpoint_id}-status",
                title=f"{endpoint.method} {endpoint.path} returns 200",
                endpoint_id=endpoint.endpoint_id,
                source_ref=endpoint.source_ref,
                assertions=[
                    models.ResponseAssertion(kind="status_code", expected=200)
                ],
            )
            for endpoint in endpoints
            if endpoint.endpoint_id in plan.endpoint_ids
        ]

    def code(self, cases: Sequence[models.ApiTestCase]) -> GeneratedSuite:
        """Represent a suite only by its approved case IDs."""
        return GeneratedSuite(tuple(case.case_id for case in cases))
