"""Project analysis boundary and offline fixture."""

from typing import Protocol

from testforge.domain.models import ApiEndpoint, ApiTestTask, ProjectProfile


class UnsupportedScopeError(ValueError):
    """Raised when the offline analyzer cannot resolve a requested scope."""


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
        """Return the offline fixture only for the supported health scope."""
        unsupported = [scope for scope in task.scope if scope != "/health"]
        if unsupported:
            raise UnsupportedScopeError(
                f"Unsupported scope: {', '.join(unsupported)}"
            )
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
