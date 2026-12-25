"""Tests for selecting literal OpenAPI path templates."""

import pytest

from testforge.domain.models import ApiEndpoint
from testforge.domain.openapi import OpenApiImportError
from testforge.service.openapi_scope import select_openapi_endpoints


@pytest.fixture
def endpoints() -> list[ApiEndpoint]:
    """Provide neighboring paths, templates, and operations on one path."""
    return [
        ApiEndpoint(
            endpoint_id=f"{method} {path}",
            method=method,
            path=path,
            source_ref="users.yaml",
        )
        for method, path in [
            ("GET", "/users2"),
            ("GET", "/users/42"),
            ("GET", "/Users"),
            ("GET", "/users/{name}"),
            ("GET", "/users/{id}"),
            ("POST", "/users"),
            ("GET", "/users"),
            ("GET", "/"),
        ]
    ]


def test_scopes_match_segments_and_preserve_operations(endpoints):
    """Root, equal, ancestor and overlapping scopes yield stable operations."""
    chosen = select_openapi_endpoints(
        endpoints, ["/users/", "/users/{id}"], "spec"
    )
    assert [x.endpoint_id for x in chosen] == [
        "GET /users",
        "POST /users",
        "GET /users/42",
        "GET /users/{id}",
        "GET /users/{name}",
    ]
    assert len(select_openapi_endpoints(endpoints, None, "spec")) == 8
    assert len(select_openapi_endpoints(endpoints, ["/"], "spec")) == 8
    assert (
        len(select_openapi_endpoints(endpoints, ["/users/{id}/"], "spec")) == 1
    )


@pytest.mark.parametrize(
    "scope",
    [
        "",
        " ",
        "/a ",
        "/a?b",
        "/a#b",
        "/a/*",
        "https://example.invalid",
        "//a",
        "/{id",
    ],
)
def test_invalid_scope(endpoints, scope):
    """Invalid scopes fail instead of expanding the selection."""
    with pytest.raises(OpenApiImportError, match="Invalid path-template scope"):
        select_openapi_endpoints(endpoints, [scope], "spec")


def test_each_scope_must_match(endpoints):
    """A matching scope cannot mask another scope without matches."""
    with pytest.raises(OpenApiImportError, match="scope/1.*matched no"):
        select_openapi_endpoints(endpoints, ["/", "/USERS"], "spec")
    with pytest.raises(OpenApiImportError, match="No API operations"):
        select_openapi_endpoints([], None, "spec")
    with pytest.raises(OpenApiImportError, match="must contain"):
        select_openapi_endpoints(endpoints, [], "spec")
