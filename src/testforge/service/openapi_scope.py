"""Select OpenAPI operations using literal path-template segments."""

import re
from collections.abc import Sequence

from testforge.domain.models import ApiEndpoint
from testforge.domain.openapi import OpenApiImportError

_TEMPLATE_SEGMENT = re.compile(r"(?:[^{}]|\{[^{}]+\})+")


def _segments(path: str, source: str, location: str) -> tuple[str, ...]:
    if path == "/":
        return ()
    parts = tuple(path[1:].removesuffix("/").split("/"))
    if (
        not path.startswith("/")
        or any(char in path for char in "?#*\\")
        or any(char.isspace() for char in path)
        or any(not _TEMPLATE_SEGMENT.fullmatch(part) for part in parts)
    ):
        raise OpenApiImportError(
            source, location, "Invalid path-template scope"
        )
    return parts


def validate_openapi_scopes(scopes: Sequence[str], source: str) -> None:
    """Validate unnormalized scope inputs before binding a task."""
    for index, scope in enumerate(scopes):
        _segments(scope, source, f"scope/{index}")


def select_openapi_endpoints(
    endpoints: Sequence[ApiEndpoint],
    scopes: Sequence[str] | None,
    source: str,
) -> list[ApiEndpoint]:
    """Select each requested scope and return a sorted union of operations."""
    if not endpoints:
        raise OpenApiImportError(source, "paths", "No API operations found")
    selected: dict[str, ApiEndpoint] = {}
    for index, scope in enumerate(scopes if scopes is not None else ["/"]):
        location = f"scope/{index}"
        prefix = _segments(scope, source, location)
        matches = [
            endpoint
            for endpoint in endpoints
            if _segments(endpoint.path, source, "paths")[: len(prefix)]
            == prefix
        ]
        if not matches:
            raise OpenApiImportError(
                source, location, "Scope matched no API operations"
            )
        selected.update((item.endpoint_id, item) for item in matches)
    if not selected:
        raise OpenApiImportError(
            source, "scope", "Scope must contain a path template"
        )
    return sorted(selected.values(), key=lambda item: (item.path, item.method))
