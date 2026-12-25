"""Map an OpenAPI document to project and endpoint contracts without I/O."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from urllib.parse import unquote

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
_VERSION = re.compile(r"3\.[01]\.[0-9]+")
_PATH = re.compile(
    r"/(?:[^/?#*\\\s{}]|\{[^/?#*\\\s{}]+\})+"
    r"(?:/(?:[^/?#*\\\s{}]|\{[^/?#*\\\s{}]+\})+)*/?"
)
_STATUS = re.compile(r"(?:[1-5][0-9]{2}|[1-5]XX|default)")
type SchemaSummary = dict[str, JsonValue] | None
type MediaSummary = dict[str, SchemaSummary]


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

    def _pointer(self, reference: _Node) -> _Node:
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

    def resolve(self, node: _Node) -> _Node:
        """Follow object-reference chains to a concrete document value."""
        origin = node.field("$ref") if isinstance(node.value, dict) else node
        chain: dict[str, _Node] = {}
        while isinstance(node.value, dict) and "$ref" in node.value:
            if node.location in chain:
                raise origin.error("Reference cycle has no concrete target")
            if node.location in self._targets:
                node = self._targets[node.location]
                break
            chain[node.location] = node
            node = self._pointer(node.field("$ref"))
        self._targets.update(dict.fromkeys(chain, node))
        return node

    def validate_all(self) -> None:
        """Check all references and reject cyclic YAML containers."""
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
                    if "$ref" in node.value:
                        self.resolve(node)
                    stack.extend((child, False) for _, child in node.items())
                else:
                    stack.extend((child, False) for child in node.elements())


def _path_item(node: _Node, references: _References) -> _Node:
    """Resolve a path item and reject ambiguous local overrides."""
    target = references.resolve(node)
    if target is node:
        return node
    local = {
        key: value for key, value in node.mapping().items() if key != "$ref"
    }
    if not isinstance(target.value, dict):
        raise node.field("$ref").error("Expected an object for a path item")
    if local.keys() & target.mapping().keys():
        raise node.error("Path item and reference define overlapping fields")
    return _Node(node.source, node.location, target.mapping() | local)


def _schema(node: _Node, references: _References) -> SchemaSummary:
    """Summarize a schema without expanding nested properties."""
    if isinstance(node.value, bool):
        return {"boolean": node.value}
    mapping = node.mapping()
    summary: dict[str, JsonValue] = {}
    if "$ref" in mapping:
        summary["$ref"] = node.field("$ref").text()
        references.resolve(node)
    for field in ("type", "format"):
        if field in mapping:
            value = node.field(field)
            if field == "type" and isinstance(value.value, list):
                summary[field] = [item.text() for item in value.elements()]
            else:
                summary[field] = value.text()
    if "nullable" in mapping:
        summary["nullable"] = node.field("nullable").flag()
    return summary


def _content(node: _Node, references: _References) -> MediaSummary:
    """Summarize schemas by media type."""
    content = {}
    for key, media in node.items():
        if not isinstance(key, str) or not key.strip():
            raise media.error("Expected a media type string")
        content[key] = (
            _schema(media.field("schema"), references)
            if "schema" in media.mapping()
            else None
        )
    return content


def _parameters(
    node: _Node, references: _References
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
        schema = item.field("schema")
        parameters[name, location] = OpenApiParameter(
            name=name,
            location=location,
            required=required,
            schema_summary=_schema(schema, references)
            if "schema" in item.mapping()
            else None,
        )
    return parameters


def _request_body(node: _Node, references: _References) -> OpenApiRequestBody:
    body = references.resolve(node)
    content = _content(body.field("content"), references)
    if not content:
        raise body.field("content").error("Expected at least one media type")
    return OpenApiRequestBody(
        required=body.field("required", False).flag(), content=content
    )


def _responses(node: _Node, references: _References) -> dict[str, MediaSummary]:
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
        responses[str(code)] = _content(
            response.field("content", {}), references
        )
    if not responses:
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

    def endpoint(self, method: str, node: _Node) -> ApiEndpoint:
        """Create one method-specific endpoint contract."""
        operation_id = node.field("operationId")
        body = node.field("requestBody")
        parameters = self.parameters | _parameters(
            node.field("parameters", []), self.references
        )
        details = OpenApiOperation(
            operation_id=operation_id.text()
            if "operationId" in node.mapping()
            else None,
            tags=[tag.text() for tag in node.field("tags", []).elements()],
            parameters=list(parameters.values()),
            request_body=_request_body(body, self.references)
            if "requestBody" in node.mapping()
            else None,
            responses=_responses(node.field("responses"), self.references),
            security=_security(node.field("security"))
            if "security" in node.mapping()
            else self.security,
        )
        return ApiEndpoint(
            endpoint_id=f"{method.upper()} {self.path}",
            method=method.upper(),
            path=self.path,
            source_ref=f"{node.source}{node.location}",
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
    if not _VERSION.fullmatch(version):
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
    references.validate_all()
    security = _security(root.field("security", []))
    endpoints = []
    for path, original in root.field("paths").items():
        if isinstance(path, str) and path.startswith("x-"):
            continue
        if not isinstance(path, str) or (
            path != "/" and not _PATH.fullmatch(path)
        ):
            raise original.error("Expected an OpenAPI path template")
        item = _path_item(original, references)
        operations = _PathOperations(
            path,
            _parameters(item.field("parameters", []), references),
            security,
            references,
        )
        endpoints.extend(
            operations.endpoint(method, item.field(method))
            for method in _METHODS
            if method in item.mapping()
        )
    return profile, endpoints
