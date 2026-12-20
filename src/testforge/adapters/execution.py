"""Execution boundary and an inert result simulator."""

from typing import Protocol
from urllib.parse import quote

from testforge.adapters.artifacts import GeneratedSuite
from testforge.domain.models import ExecutionSummary


class TestExecutor(Protocol):  # pylint: disable=too-few-public-methods
    """Execute an already checked suite descriptor."""

    def execute(self, task_id: str, suite: GeneratedSuite) -> ExecutionSummary:
        """Return counts and a reference, without logs."""


class StubTestExecutor:  # pylint: disable=too-few-public-methods
    """Count cases as simulated successes without executing tests."""

    def execute(self, task_id: str, suite: GeneratedSuite) -> ExecutionSummary:
        """Return a stable stub run reference and the case count."""
        key = quote(task_id, safe="")
        return ExecutionSummary(
            run_ref=f"stub://run/{key}", passed=len(suite.case_ids)
        )
