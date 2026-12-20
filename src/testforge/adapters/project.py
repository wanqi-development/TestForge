"""Project analysis boundary and offline fixture."""

from typing import Protocol

from testforge.domain.models import ApiEndpoint, ApiTestTask, ProjectProfile


class ProjectAnalyzer(Protocol):  # pylint: disable=too-few-public-methods
    """Produce a profile and symbolic endpoints from a task."""

    def analyze(
        self, task: ApiTestTask
    ) -> tuple[ProjectProfile, list[ApiEndpoint]]:
        """Return metadata without embedding project source."""


class StubProjectAnalyzer:  # pylint: disable=too-few-public-methods
    """Return a fixed health endpoint without reading a project."""

    def analyze(
        self, task: ApiTestTask
    ) -> tuple[ProjectProfile, list[ApiEndpoint]]:
        """Return the same offline fixture for any task."""
        source = "stub://project/health"
        profile = ProjectProfile(
            name=f"offline:{task.task_id}", source_ref=source
        )
        return profile, [
            ApiEndpoint(
                endpoint_id="health",
                method="GET",
                path="/health",
                source_ref=source,
            )
        ]
