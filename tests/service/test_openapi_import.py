"""Tests for the pure OpenAPI import service and offline fixture boundary."""

import builtins
import json
import socket
from pathlib import Path
from urllib.parse import unquote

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
    get, post = endpoints[0], endpoints[1]
    assert get.source_ref == f"{file}#/components/pathItems/Users/get"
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
    assert len(endpoints) == 2
    get, trace = endpoints[0], endpoints[1]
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
            _document(paths={"/ok": {"get": {"responses": []}}}),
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


@pytest.mark.parametrize(
    ("context", "fragment", "location"),
    [
        (
            "schemas",
            {"properties": {"id": {"$ref": "#/missing"}}},
            "/properties/id",
        ),
        ("schemas", {"$defs": {"item": {"$ref": "#/missing"}}}, "/$defs/item"),
        ("parameters", {"schema": {"$ref": "#/missing"}}, "/schema"),
        (
            "requestBodies",
            {"content": {"text/plain": {"schema": {"$ref": "#/missing"}}}},
            "/content/text~1plain/schema",
        ),
        (
            "responses",
            {"headers": {"X-Count": {"$ref": "#/missing"}}},
            "/headers/X-Count",
        ),
        ("securitySchemes", {"$ref": "#/missing"}, ""),
        ("pathItems", {"get": {"$ref": "#/missing"}}, "/get"),
        ("pathItems", {"parameters": [{"$ref": "#/missing"}]}, "/parameters/0"),
        (
            "pathItems",
            {"get": {"requestBody": {"$ref": "#/missing"}}},
            "/get/requestBody",
        ),
        (
            "pathItems",
            {"get": {"responses": {"200": {"$ref": "#/missing"}}}},
            "/get/responses/200",
        ),
        (
            "pathItems",
            {"get": {"parameters": [{"$ref": "#/missing"}]}},
            "/get/parameters/0",
        ),
        ("examples", {"$ref": "#/missing"}, ""),
    ],
)
def test_checks_unused_component_references(context, fragment, location):
    """Unused objects still participate in reference validation."""
    body = _document(components={context: {"Unused": fragment}})
    with pytest.raises(
        OpenApiImportError, match="target is missing"
    ) as failure:
        parse_openapi(OpenApiDocument("sample.json", body))
    assert (
        failure.value.location
        == f"#/components/{context}/Unused{location}/$ref"
    )


def test_checks_nested_references_outside_scope():
    """Selecting /ok does not hide a broken schema under another path."""
    body = _document()
    body["paths"]["/other"] = {
        "post": {
            "requestBody": {
                "content": {
                    "text/plain": {"schema": {"items": {"$ref": "#/missing"}}}
                }
            }
        }
    }
    with pytest.raises(
        OpenApiImportError, match="target is missing"
    ) as failure:
        profile, endpoints = parse_openapi(OpenApiDocument("sample.json", body))
        select_openapi_endpoints(endpoints, ["/ok"], profile.source_ref)
    assert failure.value.location.endswith(
        "/requestBody/content/text~1plain/schema/items/$ref"
    )


def test_extensions_and_instance_data_are_not_references():
    """Literal $ref keys never promote data and property maps to references."""
    literal = {"$ref": "#/missing"}
    body = _document(
        **{"x-sample": literal},
        components={
            "examples": {"Named": {"value": literal}},
            "schemas": {
                "Payload": {
                    "properties": {
                        "$ref": {"type": "string", "example": literal}
                    },
                    "examples": [literal],
                    "default": literal,
                    "const": literal,
                    "x-schema": literal,
                }
            },
        },
    )
    body["paths"]["x-example"] = literal
    response = body["paths"]["/ok"]["get"]["responses"]
    response["x-example"] = literal
    response["200"]["content"] = {
        "text/plain": {
            "example": literal,
            "examples": {"Named": {"value": literal}},
        }
    }
    _, endpoints = parse_openapi(OpenApiDocument("sample.json", body))
    assert endpoints[0].endpoint_id == "GET /ok"


def test_path_item_reference_chain_merges_each_layer():
    """Intermediate path item operations survive multi-level references."""
    body = _document(
        paths={"/ok": {"$ref": "#/components/pathItems/Middle"}},
        components={
            "pathItems": {
                "Middle": {
                    "$ref": "#/components/pathItems/Base",
                    "post": {"responses": {"200": {"description": "OK"}}},
                },
                "Base": {"get": {"responses": {"200": {"description": "OK"}}}},
            }
        },
    )
    _, endpoints = parse_openapi(OpenApiDocument("sample.json", body))
    assert [item.method for item in endpoints] == ["GET", "POST"]
    assert endpoints[1].source_ref.endswith(
        "#/components/pathItems/Middle/post"
    )


def test_source_ref_points_to_original_operation_through_both_chains():
    """Resolve the pointer back to the concrete operation in the input."""
    final = {
        "operationId": "original",
        "responses": {"202": {"description": "OK"}},
    }
    local = {"operationId": "local"}
    base = {"operationId": "base"}
    body = _document(
        paths={
            "/ok": {"$ref": "#/components/pathItems/Middle", "patch": local}
        },
        components={
            "pathItems": {
                "Middle": {
                    "$ref": "#/components/pathItems/Base",
                    "post": {"$ref": "#/x-operations/Alias"},
                },
                "Base": {"get": base},
            }
        },
        **{
            "x-operations": {
                "Alias": {"$ref": "#/x-operations/final%25~1~0"},
                "final%/~": final,
            }
        },
    )
    _, endpoints = parse_openapi(OpenApiDocument("sample.json", body))
    expected = {"GET": base, "POST": final, "PATCH": local}
    assert len(endpoints) == len(expected)
    for endpoint in endpoints:
        source, pointer = endpoint.source_ref.split("#", 1)
        assert source == "sample.json"
        target = body
        for token in unquote(pointer)[1:].split("/"):
            target = target[token.replace("~1", "/").replace("~0", "~")]
        assert target is expected[endpoint.method]
        assert endpoint.operation.operation_id == target["operationId"]


def test_path_item_reference_chain_rejects_conflicts():
    """Overlapping keys at any Path Item reference layer fail explicitly."""
    body = _document(
        paths={
            "/ok": {
                "$ref": "#/components/pathItems/Middle",
                "get": {"responses": {"200": {"description": "local"}}},
            }
        },
        components={
            "pathItems": {
                "Middle": {"$ref": "#/components/pathItems/Base"},
                "Base": {
                    "get": {"responses": {"200": {"description": "base"}}}
                },
            }
        },
    )
    with pytest.raises(OpenApiImportError, match="conflicting fields"):
        parse_openapi(OpenApiDocument("sample.json", body))


def test_31_responses_may_be_omitted_but_explicit_responses_are_validated():
    """OpenAPI 3.1 permits omission while validating supplied Responses."""
    body = _document()
    del body["paths"]["/ok"]["get"]["responses"]
    _, endpoints = parse_openapi(OpenApiDocument("sample.json", body))
    assert endpoints[0].operation.responses == {}
    body["paths"]["/ok"]["get"]["responses"] = {}
    with pytest.raises(OpenApiImportError, match="at least one response"):
        parse_openapi(OpenApiDocument("sample.json", body))
    body["paths"]["/ok"]["get"]["responses"] = {"bad": {}}
    with pytest.raises(OpenApiImportError, match="HTTP response status"):
        parse_openapi(OpenApiDocument("sample.json", body))


def test_30_responses_remain_required():
    """OpenAPI 3.0 continues to require at least one response."""
    body = _document(openapi="3.0.3")
    del body["paths"]["/ok"]["get"]["responses"]
    with pytest.raises(OpenApiImportError, match="at least one response"):
        parse_openapi(OpenApiDocument("sample.json", body))


def _parameter_document(fields, *, referenced):
    parameter = {"name": "q", "in": "query", **fields}
    body = _document(components={"parameters": {"P": parameter}})
    body["paths"]["/ok"]["get"]["parameters"] = [
        {"$ref": "#/components/parameters/P"} if referenced else parameter
    ]
    return body


@pytest.mark.parametrize("referenced", [False, True])
@pytest.mark.parametrize("schema", [{"type": "string"}, {}, None])
def test_parameter_content_preserves_media_and_schema(referenced, schema):
    """Retain the media type even if its optional schema is absent."""
    media = {} if schema is None else {"schema": schema}
    body = _parameter_document(
        {"content": {"text/plain": media}}, referenced=referenced
    )
    _, endpoints = parse_openapi(OpenApiDocument("sample.json", body))
    assert endpoints[0].operation.parameters[0].schema_summary == {
        "media_type": "text/plain",
        "schema": schema,
    }


@pytest.mark.parametrize("referenced", [False, True])
@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({}, "exactly one of schema or content"),
        (
            {"schema": {}, "content": {"text/plain": {}}},
            "exactly one of schema or content",
        ),
        ({"content": {}}, "exactly one media type"),
        (
            {"content": {"text/plain": {}, "application/json": {}}},
            "exactly one media type",
        ),
    ],
)
def test_parameter_content_rejects_invalid_shape(referenced, fields, reason):
    """Enforce the same content rules for direct and referenced parameters."""
    body = _parameter_document(fields, referenced=referenced)
    with pytest.raises(OpenApiImportError, match=reason):
        parse_openapi(OpenApiDocument("sample.json", body))


@pytest.mark.parametrize(
    ("version", "schema", "expected"),
    [
        (
            "3.0.3",
            {"type": "string", "nullable": True},
            {"type": "string", "nullable": True},
        ),
        ("3.1.1", {"type": "string"}, {"type": "string"}),
        ("3.1.1", {"type": ["string", "null"]}, {"type": ["string", "null"]}),
        ("3.1.1", True, {"boolean": True}),
    ],
)
def test_schema_summaries_follow_openapi_version(version, schema, expected):
    """Version-specific schema forms retain their JSON Schema meaning."""
    body = _document(openapi=version)
    body["paths"]["/ok"]["get"]["responses"]["200"]["content"] = {
        "application/json": {"schema": schema}
    }
    _, endpoints = parse_openapi(OpenApiDocument("sample.json", body))
    assert (
        endpoints[0].operation.responses["200"]["application/json"] == expected
    )


def test_31_nullable_does_not_override_union_or_boolean_schema():
    """Treat nullable as an unknown keyword, not a JSON Schema assertion."""
    body = _document()
    body["paths"]["/ok"]["get"]["responses"]["200"]["content"] = {
        "application/json": {
            "schema": {
                "anyOf": [False, {"type": ["string", "null"]}],
                "nullable": True,
            }
        },
        "text/plain": {"schema": {"type": "string", "nullable": True}},
    }
    _, endpoints = parse_openapi(OpenApiDocument("sample.json", body))
    assert endpoints[0].operation.responses["200"] == {
        "application/json": {
            "anyOf": [{"boolean": False}, {"type": ["string", "null"]}]
        },
        "text/plain": {"type": "string"},
    }


@pytest.mark.parametrize(
    "schema", [False, {"type": ["string", "null"]}, {"type": "null"}]
)
def test_30_rejects_schema_forms_introduced_in_31(schema):
    """OpenAPI 3.0 requires a Schema Object and a single non-null type."""
    body = _document(openapi="3.0.3")
    body["paths"]["/ok"]["get"]["responses"]["200"]["content"] = {
        "text/plain": {"schema": schema}
    }
    with pytest.raises(
        OpenApiImportError, match="Expected an object|Expected a schema type"
    ):
        parse_openapi(OpenApiDocument("sample.json", body))


@pytest.mark.parametrize("version", ["3.0.3", "3.1.1"])
def test_schema_ref_sibling_rules_depend_on_openapi_version(version):
    """Only 3.1 gives schema siblings meaning alongside $ref."""
    schema = {"$ref": "#/components/schemas/Target", "type": "string"}
    body = _document(
        openapi=version, components={"schemas": {"Target": {"type": "number"}}}
    )
    content = {"text/plain": {"schema": schema}}
    body["paths"]["/ok"]["get"]["responses"]["200"]["content"] = content
    _, endpoints = parse_openapi(OpenApiDocument("sample.json", body))
    summary = endpoints[0].operation.responses["200"]["text/plain"]
    assert summary == (
        {"$ref": schema["$ref"]} if version == "3.0.3" else schema
    )
    schema["allOf"] = [{"$ref": "#/missing"}]
    if version == "3.0.3":
        _, endpoints = parse_openapi(OpenApiDocument("sample.json", body))
        assert endpoints[0].operation.responses["200"]["text/plain"] == summary
    else:
        with pytest.raises(OpenApiImportError, match="target is missing"):
            parse_openapi(OpenApiDocument("sample.json", body))


def test_31_ref_to_boolean_schema_and_concrete_recursive_schema():
    """Follow boolean refs and concrete recursion, but reject alias cycles."""
    schemas = {
        "Bool": False,
        "Concrete": {"$ref": "#/components/schemas/Concrete", "type": "object"},
    }
    body = _document(components={"schemas": schemas})
    ref = {"$ref": "#/components/schemas/Bool"}
    body["paths"]["/ok"]["get"]["responses"]["200"]["content"] = {
        "text/plain": {"schema": ref}
    }
    _, endpoints = parse_openapi(OpenApiDocument("sample.json", body))
    assert endpoints[0].operation.responses["200"]["text/plain"] == ref
    schemas["Alias"] = {"$ref": "#/components/schemas/Alias"}
    with pytest.raises(
        OpenApiImportError, match="cycle has no concrete target"
    ):
        parse_openapi(OpenApiDocument("sample.json", body))
