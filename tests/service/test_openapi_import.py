"""Tests for the pure OpenAPI import service and offline fixture boundary."""

import builtins
import json
import socket
from pathlib import Path

import pytest

from testforge.domain.openapi import OpenApiImportError
from testforge.repository.openapi import OpenApiDocument, read_openapi_document
from testforge.service.openapi_import import parse_openapi
from testforge.service.openapi_scope import select_openapi_endpoints

_FIXTURES = Path(__file__).parents[1] / "fixtures" / "openapi"
_POINTER = {"$ref": "#/components/schemas/User~1Info~0"}


def test_extracts_yaml_31_operations():
    """Import recursive schemas, operation overrides and inherited security."""
    file = _FIXTURES / "users-3.1.yaml"
    profile, endpoints = parse_openapi(read_openapi_document(file))
    assert profile.name == "Users"
    assert profile.openapi.model_dump() == {
        "path": str(file),
        "openapi_version": "3.1.0",
        "info_version": "1.4",
    }
    assert [endpoint.endpoint_id for endpoint in endpoints] == [
        "GET /users",
        "POST /users",
    ]
    get, post = endpoints
    assert get.source_ref == f"{file}#/paths/~1users/get"
    assert get.operation.operation_id == "listUsers"
    assert get.operation.tags == ["users"]
    assert [item.model_dump() for item in get.operation.parameters] == [
        {
            "name": "limit",
            "location": "query",
            "required": True,
            "schema_summary": {"type": "integer"},
        },
        {
            "name": "locale",
            "location": "header",
            "required": False,
            "schema_summary": {"type": "string"},
        },
    ]
    assert get.operation.responses == {
        "200": {"application/json": _POINTER},
        "default": {},
    }
    assert get.operation.security == [{"userAuth": ["read"]}]
    assert post.operation.security == []
    assert post.operation.request_body.required is True
    assert post.operation.request_body.content == {
        "application/json": _POINTER,
        "text/plain": {"type": "string"},
    }
    assert "fixture-not-in-summary" not in get.model_dump_json()


def test_extracts_json_30_operations():
    """Read JSON 3.0 statuses, operation security and standard TRACE."""
    profile, endpoints = parse_openapi(
        read_openapi_document(_FIXTURES / "status-3.0.json")
    )
    assert profile.openapi.openapi_version == "3.0.3"
    assert profile.openapi.info_version == "2"
    get, trace = endpoints
    assert trace.endpoint_id == "TRACE /status"
    assert get.operation.security == [{"statusKey": []}]
    assert get.operation.responses == {
        "200": {"application/json": {"type": "string", "nullable": True}}
    }


def _document(**fields) -> dict:
    return {
        "openapi": "3.1.1",
        "info": {"title": "Sample", "version": "1"},
        "paths": {
            "/ok": {"get": {"responses": {"200": {"description": "OK"}}}}
        },
    } | fields


@pytest.mark.parametrize(
    ("body", "location", "reason"),
    [
        ([], "#", "Expected an object"),
        ({"swagger": "2.0"}, "#/swagger", "not supported"),
        (_document(openapi="3.2.0"), "#/openapi", "3.0.x or 3.1.x"),
        (_document(info=[]), "#/info", "Expected an object"),
        (_document(paths=[]), "#/paths", "Expected an object"),
        (
            _document(paths={"/ok": {"get": {}}}),
            "#/paths/~1ok/get/responses",
            "Expected an object",
        ),
        (
            _document(
                paths={"/ok": {"$ref": "#/x-schema"}}, **{"x-schema": True}
            ),
            "#/paths/~1ok/$ref",
            "Expected an object",
        ),
    ],
)
def test_structure_errors(body, location, reason):
    """Report malformed structures at the relevant document pointer."""
    with pytest.raises(OpenApiImportError, match=reason) as failure:
        parse_openapi(OpenApiDocument("fixture.json", body))
    assert failure.value.location == location


@pytest.mark.parametrize(
    ("reference", "message"),
    [
        ("#/missing", "target is missing"),
        ("#/paths/~2ok", "Invalid JSON Pointer escape"),
        ("#/paths/%zz", "Invalid JSON Pointer percent escape"),
        ("#/x-number", "target must be an object"),
        ("#/x-cycle", "cycle has no concrete target"),
        ("./other.yaml#/paths", "Only document-local"),
        ("file:///other.yaml#/paths", "Only document-local"),
        ("https://example.invalid/other.yaml#/paths", "Only document-local"),
    ],
)
def test_references_outside_scope_are_checked_without_io(
    tmp_path, monkeypatch, reference, message
):
    """A matching scope cannot hide broken references in another path."""
    body = _document(**{"x-number": 3, "x-cycle": {"$ref": "#/paths/~1other"}})
    body["paths"]["/other"] = {"$ref": reference}
    file = tmp_path / "fixture.json"
    file.write_text(json.dumps(body), encoding="utf-8")
    real_open = builtins.open
    opened = []

    def only_input(source, *args, **kwargs):
        opened.append(source)
        assert source == str(file)
        return real_open(source, *args, **kwargs)

    def forbid_network(*_args, **_kwargs):
        pytest.fail("OpenAPI import must not contact a network")

    with monkeypatch.context() as patch:
        patch.setattr(builtins, "open", only_input)
        patch.setattr(socket, "getaddrinfo", forbid_network)
        patch.setattr(socket.socket, "connect", forbid_network)
        with pytest.raises(OpenApiImportError, match=message) as failure:
            profile, endpoints = parse_openapi(read_openapi_document(file))
            select_openapi_endpoints(endpoints, ["/ok"], profile.source_ref)
    assert opened == [str(file)]
    assert failure.value.source == str(file)
    assert failure.value.location.endswith("/$ref")


def test_reference_to_array_member():
    """Resolve array indexes and percent-encoded pointer tokens."""
    body = _document(**{"x results": [{"description": "OK"}]})
    body["paths"]["/ok"]["get"]["responses"]["200"] = {
        "$ref": "#/x%20results/0"
    }
    _, endpoints = parse_openapi(OpenApiDocument("sample.json", body))
    assert endpoints[0].operation.responses == {"200": {}}
