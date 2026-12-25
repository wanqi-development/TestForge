"""Map an OpenAPI document to project and endpoint contracts without I/O."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from urllib.parse import quote, unquote

from pydantic import JsonValue

from testforge.domain.models import ApiEndpoint, ProjectProfile
from testforge.domain.openapi import (
    OpenApiImportError,
    OpenApiOperation,
    OpenApiParameter,
    OpenApiRequestBody,
    OpenApiSource,
)
from testforge.repository.openapi import OpenApiDocument

_METHODS = ("get", "post", "put", "patch", "delete", "head", "options", "trace")
_VERSION = re.compile(r"3\.([01])\.[0-9]+")
_PATH = re.compile(
    r"/(?:[^/?#*\\\s{}]|\{[^/?#*\\\s{}]+\})+"
    r"(?:/(?:[^/?#*\\\s{}]|\{[^/?#*\\\s{}]+\})+)*/?"
)
_STATUS = re.compile(r"(?:[1-5][0-9]{2}|[1-5]XX|default)")
type SchemaSummary = dict[str, JsonValue] | None
type MediaSummary = dict[str, SchemaSummary]


# Only these fields carry typed OpenAPI objects. Examples, extensions and
# schema keyword values that are instance data are deliberately not walked.
_REFERENCE_FIELDS = {
    "root": {
        "components": "components",
        "paths": "extmap:pathItem",
        "webhooks": "map:pathItem",
    },
    "components": {
        "schemas": "map:schema",
        "responses": "map:response",
        "parameters": "map:parameter",
        "examples": "map:example",
        "requestBodies": "map:requestBody",
        "headers": "map:header",
        "securitySchemes": "map:securityScheme",
        "links": "map:link",
        "callbacks": "map:callback",
        "pathItems": "map:pathItem",
    },
    "pathItem": {
        **dict.fromkeys(_METHODS, "operation"),
        "parameters": "list:parameter",
    },
    "operation": {
        "parameters": "list:parameter",
        "requestBody": "requestBody",
        "responses": "extmap:response",
        "callbacks": "map:callback",
    },
    "parameter": {
        "schema": "schema",
        "content": "map:media",
        "examples": "map:example",
    },
    "header": {
        "schema": "schema",
        "content": "map:media",
        "examples": "map:example",
    },
    "requestBody": {"content": "map:media"},
    "response": {
        "content": "map:media",
        "headers": "map:header",
        "links": "map:link",
    },
    "media": {
        "schema": "schema",
        "examples": "map:example",
        "encoding": "map:encoding",
    },
    "encoding": {"headers": "map:header"},
    "schema": {
        **dict.fromkeys(("allOf", "anyOf", "oneOf"), "list:schema"),
        **dict.fromkeys(("items", "additionalProperties", "not"), "schema"),
        "properties": "map:schema",
    },
}
_SCHEMA_31_FIELDS = {
    **dict.fromkeys(
        ("$defs", "definitions", "dependentSchemas", "patternProperties"),
        "map:schema",
    ),
    **dict.fromkeys(
        (
            "contains",
            "if",
            "then",
            "else",
            "propertyNames",
            "unevaluatedItems",
            "unevaluatedProperties",
            "contentSchema",
        ),
        "schema",
    ),
    "prefixItems": "list:schema",
}
_OBJECT_REFERENCES = {
    "operation",
    "parameter",
    "requestBody",
    "response",
    "header",
    "securityScheme",
    "example",
    "link",
    "callback",
}
_SCHEMA_TYPES = {"array", "boolean", "integer", "number", "object", "string"}


@dataclass(frozen=True)
class _Node:
    source: str
    location: str
    value: object

    def error(self, reason: str) -> OpenApiImportError:
        """Return a safe source-located import error."""
        return OpenApiImportError(self.source, self.location, reason)

    def child(self, key: str | int, value: object) -> "_Node":
        """Create a child node with an escaped pointer location."""
        token = str(key).replace("~", "~0").replace("/", "~1")
        return _Node(self.source, f"{self.location}/{token}", value)

    def mapping(self) -> dict:
        """Require the current value to be an object."""
        if not isinstance(self.value, dict):
            raise self.error("Expected an object")
        return self.value

    def field(self, key: str, default: object = None) -> "_Node":
        """Return a named object field or its default."""
        return self.child(key, self.mapping().get(key, default))

    def items(self) -> Iterator[tuple[object, "_Node"]]:
        """Iterate object members with source locations."""
        for key, value in self.mapping().items():
            yield key, self.child(str(key), value)

    def elements(self) -> Iterator["_Node"]:
        """Iterate array items with source locations."""
        if not isinstance(self.value, list):
            raise self.error("Expected an array")
        for index, value in enumerate(self.value):
            yield self.child(index, value)

    def text(self, *, allow_empty: bool = False) -> str:
        """Require a string value."""
        if not isinstance(self.value, str) or (
            not allow_empty and not self.value.strip()
        ):
            raise self.error(
                "Expected a string"
                if allow_empty
                else "Expected a non-empty string"
            )
        return self.value

    def flag(self) -> bool:
        """Require a boolean value."""
        if not isinstance(self.value, bool):
            raise self.error("Expected a boolean")
        return self.value


class _References:
    """Resolve local pointers, validating references throughout the document."""

    def __init__(self, root: _Node) -> None:
        """Create a resolver for one document."""
        self.root = root
        self._targets: dict[str, _Node] = {}
        self._schema_targets: dict[str, _Node] = {}

    def pointer(self, reference: _Node) -> _Node:
        """Resolve one document-local JSON Pointer without external I/O."""
        value = reference.text()
        if not value.startswith("#/"):
            raise reference.error(
                "Only document-local #/ references are allowed"
            )
        if re.search(r"%(?![0-9a-fA-F]{2})", value):
            raise reference.error("Invalid JSON Pointer percent escape")
        try:
            pointer = unquote(value[2:], errors="strict")
        except UnicodeError:
            raise reference.error("Invalid JSON Pointer UTF-8") from None
        node = self.root
        for part in pointer.split("/"):
            if re.search(r"~(?![01])", part):
                raise reference.error("Invalid JSON Pointer escape")
            token = part.replace("~1", "/").replace("~0", "~")
            if isinstance(node.value, dict) and token in node.value:
                node = node.child(token, node.value[token])
            elif isinstance(node.value, list) and re.fullmatch(
                r"0|[1-9][0-9]*", token
            ):
                if len(token) > len(str(len(node.value))) or int(token) >= len(
                    node.value
                ):
                    raise reference.error("JSON Pointer target is missing")
                node = node.child(token, node.value[int(token)])
            else:
                raise reference.error("JSON Pointer target is missing")
        if not isinstance(node.value, (dict, bool)):
            raise reference.error(
                "Reference target must be an object or boolean schema"
            )
        return node

    def resolve(self, node: _Node, *, schema: bool = False) -> _Node:
        """Follow aliases; a 3.1 schema with siblings is already concrete."""
        targets = self._schema_targets if schema else self._targets
        chain: set[str] = set()
        while (
            isinstance(node.value, dict)
            and "$ref" in node.value
            and (not schema or len(node.value) == 1)
        ):
            if node.location in chain:
                raise node.field("$ref").error(
                    "Reference cycle has no concrete target"
                )
            if node.location in targets:
                node = targets[node.location]
                break
            chain.add(node.location)
            node = self.pointer(node.field("$ref"))
        targets.update(dict.fromkeys(chain, node))
        return node

    def validate_containers(self) -> None:
        """Reject cyclic YAML containers without interpreting extension data."""
        active: set[int] = set()
        complete: set[int] = set()
        stack = [(self.root, False)]
        while stack:
            node, leaving = stack.pop()
            marker = id(node.value)
            if leaving:
                active.remove(marker)
                complete.add(marker)
            elif (
                isinstance(node.value, (dict, list)) and marker not in complete
            ):
                if marker in active:
                    raise node.error("Cyclic YAML aliases are not supported")
                active.add(marker)
                stack.append((node, True))
                if isinstance(node.value, dict):
                    stack.extend((child, False) for _, child in node.items())
                else:
                    stack.extend((child, False) for child in node.elements())


def _reference_children(
    node: _Node, kind: str, *, modern: bool
) -> Iterator[tuple[_Node, str]]:
    """Yield values with their OpenAPI/JSON Schema context."""
    if kind.startswith("list:") and isinstance(node.value, list):
        yield from ((child, kind[5:]) for child in node.elements())
    if not isinstance(node.value, dict):
        return
    if kind == "callback":
        kind = "extmap:pathItem"
    container, _, entry = kind.partition(":")
    if container in {"map", "extmap"}:
        for key, child in node.items():
            if container != "extmap" or not str(key).startswith("x-"):
                yield child, entry
    fields = _REFERENCE_FIELDS.get(kind, {})
    if kind == "schema" and modern:
        fields = fields | _SCHEMA_31_FIELDS
    for field, child_kind in fields.items():
        if field in node.value:
            yield node.field(field), child_kind


def _scan_references(references: _References, *, modern: bool) -> None:
    """Check local references in typed positions before scope selection."""
    visited: set[tuple[int, str]] = set()
    stack = [(references.root, "root")]
    while stack:
        node, kind = stack.pop()
        marker = (id(node.value), kind)
        if marker in visited or not isinstance(node.value, (list, dict)):
            continue
        visited.add(marker)
        if isinstance(node.value, dict) and "$ref" in node.value:
            if kind == "pathItem":
                # Path Item siblings remain meaningful at every link.
                if not isinstance(references.resolve(node).value, dict):
                    raise node.field("$ref").error(
                        "Expected an object for a path item"
                    )
                stack.append((references.pointer(node.field("$ref")), kind))
            elif kind in _OBJECT_REFERENCES or (
                kind == "schema" and not modern
            ):
                target = references.resolve(node)
                if not isinstance(target.value, dict):
                    raise node.field("$ref").error(
                        "Expected an object for a reference"
                    )
                stack.append((target, kind))
                continue
            elif kind == "schema":
                # 3.1 $ref is an applicator with meaningful siblings. Follow
                # its edge without expanding recursion into an infinite tree.
                target = references.resolve(node, schema=True)
                if target is node:
                    target = references.pointer(node.field("$ref"))
                stack.append((target, kind))
        stack.extend(_reference_children(node, kind, modern=modern))


def _path_item(node: _Node, references: _References) -> dict[str, _Node]:
    """Collect path fields from all layers with their actual source nodes."""
    fields: dict[str, _Node] = {}
    current = node
    # The scan already validated the reference chain, including cycles.
    while True:
        for key, child in current.items():
            if key == "$ref":
                continue
            if key in fields:
                raise current.error(
                    "Path item reference chain has conflicting fields"
                )
            fields[key] = child
        if "$ref" not in current.mapping():
            return fields
        current = references.pointer(current.field("$ref"))


def _schema_type(value: _Node, *, modern: bool) -> str | list[str]:
    allowed = _SCHEMA_TYPES | {"null"} if modern else _SCHEMA_TYPES
    if modern and isinstance(value.value, list):
        types = [item.text() for item in value.elements()]
        if (
            not types
            or len(set(types)) != len(types)
            or not set(types) <= allowed
        ):
            raise value.error("Expected non-empty, unique JSON Schema types")
        return types
    if not isinstance(value.value, str) or value.value not in allowed:
        raise value.error("Expected a schema type for this OpenAPI version")
    return value.value


def _schema(node: _Node, version: str) -> SchemaSummary:
    """Summarize a schema without expanding nested properties or references."""
    modern = version.startswith("3.1")
    if isinstance(node.value, bool) and modern:
        return {"boolean": node.value}
    mapping = node.mapping()
    summary: dict[str, JsonValue] = {}
    if "$ref" in mapping:
        summary["$ref"] = node.field("$ref").text()
        if not modern:
            # OpenAPI 3.0 uses a Reference Object here; siblings are ignored.
            return summary
    if "type" in mapping:
        summary["type"] = _schema_type(node.field("type"), modern=modern)
    if "format" in mapping:
        summary["format"] = node.field("format").text(allow_empty=True)
    if not modern and "type" in mapping and "nullable" in mapping:
        summary["nullable"] = node.field("nullable").flag()
    # In 3.1 nullable is an unknown keyword, not a nullability constraint.
    for field in ("oneOf", "anyOf", "allOf"):
        if field in mapping:
            summary[field] = [
                _schema(child, version)
                for child in node.field(field).elements()
            ]
    return summary


def _content(node: _Node, version: str) -> MediaSummary:
    """Summarize schemas by media type."""
    content = {}
    for key, media in node.items():
        if not isinstance(key, str) or not key.strip():
            raise media.error("Expected a media type string")
        content[key] = (
            _schema(media.field("schema"), version)
            if "schema" in media.mapping()
            else None
        )
    return content


def _parameters(
    node: _Node, references: _References, version: str
) -> dict[tuple[str, str], OpenApiParameter]:
    """Parse unique parameters keyed by name and location."""
    parameters = {}
    for original in node.elements():
        item = references.resolve(original)
        name = item.field("name").text()
        location = item.field("in").text()
        required = item.field("required", False).flag()
        if location not in {"path", "query", "header", "cookie"}:
            raise item.field("in").error("Unsupported parameter location")
        if location == "path" and not required:
            raise item.field("required").error(
                "Path parameter must be required"
            )
        if (name, location) in parameters:
            raise original.error("Duplicate parameter name and location")
        has_schema = "schema" in item.mapping()
        has_content = "content" in item.mapping()
        if has_schema == has_content:
            raise item.error(
                "Parameter must define exactly one of schema or content"
            )
        if has_schema:
            schema_summary = _schema(item.field("schema"), version)
        else:
            content = item.field("content")
            if len(content.mapping()) != 1:
                raise content.error(
                    "Parameter content must define exactly one media type"
                )
            media_type, schema = next(iter(_content(content, version).items()))
            schema_summary = {"media_type": media_type, "schema": schema}
        parameters[name, location] = OpenApiParameter(
            name=name,
            location=location,
            required=required,
            schema_summary=schema_summary,
        )
    return parameters


def _request_body(
    node: _Node, references: _References, version: str
) -> OpenApiRequestBody:
    body = references.resolve(node)
    content = _content(body.field("content"), version)
    if not content:
        raise body.field("content").error("Expected at least one media type")
    return OpenApiRequestBody(
        required=body.field("required", False).flag(), content=content
    )


def _responses(
    node: _Node, references: _References, version: str, *, required: bool = True
) -> dict[str, MediaSummary]:
    responses = {}
    for code, item in node.items():
        if isinstance(code, str) and code.startswith("x-"):
            continue
        if not isinstance(code, (int, str)) or not _STATUS.fullmatch(str(code)):
            raise item.error("Expected an HTTP response status or default")
        if str(code) in responses:
            raise item.error("Duplicate HTTP response status")
        response = references.resolve(item)
        response.field("description").text(allow_empty=True)
        responses[str(code)] = _content(response.field("content", {}), version)
    if not responses and required:
        raise node.error("Expected at least one response")
    return responses


def _security(node: _Node) -> list[dict[str, list[str]]]:
    result = []
    for requirement in node.elements():
        schemes = {}
        for name, scopes in requirement.items():
            if not isinstance(name, str) or not name.strip():
                raise scopes.error("Expected a security scheme name")
            schemes[name] = [scope.text() for scope in scopes.elements()]
        result.append(schemes)
    return result


@dataclass(frozen=True)
class _PathOperations:
    path: str
    parameters: dict[tuple[str, str], OpenApiParameter]
    security: list[dict[str, list[str]]]
    references: _References
    version: str

    def endpoint(self, method: str, node: _Node) -> ApiEndpoint:
        """Create one method-specific endpoint contract."""
        operation_id = node.field("operationId")
        body = node.field("requestBody")
        parameters = self.parameters | _parameters(
            node.field("parameters", []), self.references, self.version
        )
        details = OpenApiOperation(
            operation_id=operation_id.text()
            if "operationId" in node.mapping()
            else None,
            tags=[tag.text() for tag in node.field("tags", []).elements()],
            parameters=list(parameters.values()),
            request_body=_request_body(body, self.references, self.version)
            if "requestBody" in node.mapping()
            else None,
            responses=_responses(
                node.field("responses", {}),
                self.references,
                self.version,
                required=(
                    self.version.startswith("3.0")
                    or "responses" in node.mapping()
                ),
            ),
            security=_security(node.field("security"))
            if "security" in node.mapping()
            else self.security,
        )
        return ApiEndpoint(
            endpoint_id=f"{method.upper()} {self.path}",
            method=method.upper(),
            path=self.path,
            source_ref=f"{node.source}#{quote(node.location[1:], safe='/')}",
            operation=details,
        )


def parse_openapi(
    document: OpenApiDocument,
) -> tuple[ProjectProfile, list[ApiEndpoint]]:
    """Validate and extract an OpenAPI 3.0 or 3.1 document's operations."""
    root = _Node(document.source, "#", document.data)
    if "swagger" in root.mapping() and "openapi" not in root.mapping():
        raise root.field("swagger").error("Swagger versions are not supported")
    version = root.field("openapi").text()
    version_match = _VERSION.fullmatch(version)
    if version_match is None:
        raise root.field("openapi").error(
            "Expected an OpenAPI 3.0.x or 3.1.x version"
        )
    info = root.field("info")
    profile = ProjectProfile(
        name=info.field("title").text(),
        source_ref=document.source,
        openapi=OpenApiSource(
            path=document.source,
            openapi_version=version,
            info_version=info.field("version").text(),
        ),
    )
    references = _References(root)
    references.validate_containers()
    _scan_references(references, modern=version_match[1] == "1")
    security = _security(root.field("security", []))
    endpoints = []
    for path, original in root.field("paths").items():
        if not isinstance(path, str):
            raise original.error("Expected an OpenAPI path template")
        if path.startswith("x-"):
            continue
        if path != "/" and not _PATH.fullmatch(path):
            raise original.error("Expected an OpenAPI path template")
        item = _path_item(original, references)
        operations = _PathOperations(
            path,
            _parameters(
                item.get("parameters", original.field("parameters", [])),
                references,
                version,
            ),
            security,
            references,
            version,
        )
        endpoints.extend(
            operations.endpoint(method, references.resolve(item[method]))
            for method in _METHODS
            if method in item
        )
    return profile, endpoints
