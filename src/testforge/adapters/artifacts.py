"""Artifact repository contract and an in-memory implementation."""

from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import quote


@dataclass(frozen=True)
class GeneratedSuite:
    """Inert artifact descriptor; identifies cases without executable code."""

    case_ids: tuple[str, ...]


class ArtifactStore(Protocol):
    """Repository boundary for generated artifact descriptors."""

    def put(self, task_id: str, attempt: int, suite: GeneratedSuite) -> str:
        """Store at a stable task/attempt key and return a reference."""

    def get(self, reference: str) -> GeneratedSuite:
        """Read the descriptor for a reference returned by put."""


@dataclass
class MemoryArtifactStore:
    """Store descriptors in memory under deterministic references."""

    _artifacts: dict[str, GeneratedSuite] = field(
        default_factory=dict, init=False
    )

    def put(self, task_id: str, attempt: int, suite: GeneratedSuite) -> str:
        """Store a descriptor without creating a file."""
        key = quote(task_id, safe="")
        reference = f"stub://artifact/{key}/{attempt}"
        self._artifacts[reference] = suite
        return reference

    def get(self, reference: str) -> GeneratedSuite:
        """Read a descriptor without accessing the filesystem."""
        return self._artifacts[reference]
