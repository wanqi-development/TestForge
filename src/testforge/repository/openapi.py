"""Read explicitly selected local OpenAPI files using safe decoders."""

import json
import os
import re
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml
from yaml.events import (
    AliasEvent,
    MappingEndEvent,
    MappingStartEvent,
    SequenceEndEvent,
    SequenceStartEvent,
)

from testforge.domain.openapi import OpenApiImportError

_MAX_BYTES = 16 * 1024 * 1024
_MAX_NODES = 200_000
_MAX_DEPTH = 100
_MAX_ALIASES = 100
# Treat escaped strings as single tokens; json.loads still checks syntax.
_JSON_TOKENS = re.compile(
    r'"(?:[^"\\]++|\\[\s\S])*+"?|[{}\[\]]|[^"{}\[\]:,\s]++'
)


@dataclass(frozen=True)
class OpenApiDocument:
    """Decoded document and its local source label."""

    source: str
    data: object


class _Yaml12SafeLoader(yaml.SafeLoader):  # pylint: disable=too-many-ancestors
    """Safe YAML 1.2 loader (only true/false are implicit booleans)."""


_Yaml12SafeLoader.yaml_implicit_resolvers = {
    key: [
        (tag, pattern)
        for tag, pattern in resolvers
        if tag != "tag:yaml.org,2002:bool"
    ]
    for key, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_Yaml12SafeLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool",
    re.compile(r"^(?:true|false)$", re.IGNORECASE),
    "tTfF",
)


def _open_nonblocking(path: str, flags: int) -> int:
    # Windows has no O_NONBLOCK; O_BINARY preserves text-file byte semantics.
    flags |= getattr(os, "O_NONBLOCK", 0)
    if sys.platform == "win32":
        flags |= getattr(os, "O_BINARY", 0)
    return os.open(path, flags)


def _read_text(source: str) -> str:
    try:
        with open(source, "rb", opener=_open_nonblocking) as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                raise OpenApiImportError(source, "#", "Expected a regular file")
            content = file.read(_MAX_BYTES + 1)
            if len(content) > _MAX_BYTES:
                raise OpenApiImportError(
                    source, "#", "Input file exceeds size limit"
                )
            return content.decode("utf-8-sig")
    except UnicodeError:
        raise OpenApiImportError(source, "#", "Expected UTF-8 text") from None
    except OpenApiImportError:
        raise
    except (OSError, ValueError):
        raise OpenApiImportError(
            source, "#", "Cannot read local file"
        ) from None


def _check_json_budget(source: str, text: str) -> None:
    depth = 0
    nodes = 0
    for match in _JSON_TOKENS.finditer(text):
        token = text[match.start()]
        if token in "]}":
            depth = max(0, depth - 1)
            continue
        nodes += 1
        if nodes > _MAX_NODES:
            raise OpenApiImportError(source, "#", "JSON node limit exceeded")
        if token in "[{":
            depth += 1
            if depth > _MAX_DEPTH:
                raise OpenApiImportError(
                    source, "#", "JSON nesting limit exceeded"
                )


def _check_yaml_budget(source: str, text: str) -> None:
    depth = 0
    aliases = 0
    for nodes, event in enumerate(
        yaml.parse(text, Loader=_Yaml12SafeLoader), start=1
    ):
        if nodes > _MAX_NODES:
            raise OpenApiImportError(source, "#", "YAML node limit exceeded")
        if isinstance(event, AliasEvent):
            aliases += 1
            if aliases > _MAX_ALIASES:
                raise OpenApiImportError(
                    source, "#", "YAML alias limit exceeded"
                )
        if isinstance(event, (MappingStartEvent, SequenceStartEvent)):
            depth += 1
            if depth > _MAX_DEPTH:
                raise OpenApiImportError(
                    source, "#", "YAML nesting limit exceeded"
                )
        elif isinstance(event, (MappingEndEvent, SequenceEndEvent)):
            depth -= 1


def _decode(source: str, suffix: str, text: str) -> object:
    kind = "JSON" if suffix == ".json" else "YAML"
    try:
        if kind == "JSON":
            _check_json_budget(source, text)
            return json.loads(text)
        _check_yaml_budget(source, text)
        return yaml.load(text, Loader=_Yaml12SafeLoader)
    except OpenApiImportError:
        raise
    except json.JSONDecodeError as error:
        position = f"line {error.lineno}, column {error.colno}"
        raise OpenApiImportError(
            source, position, "Invalid JSON syntax"
        ) from None
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        position = (
            f"line {mark.line + 1}, column {mark.column + 1}" if mark else "#"
        )
        raise OpenApiImportError(
            source, position, "Invalid YAML syntax"
        ) from None
    except RecursionError:
        raise OpenApiImportError(
            source, "#", f"{kind} nesting limit exceeded"
        ) from None
    except ValueError:
        raise OpenApiImportError(
            source, "#", f"Cannot decode {kind} document"
        ) from None


def read_openapi_document(file: str | Path) -> OpenApiDocument:
    """Read a regular UTF-8 JSON or YAML file without resolving references."""
    source = str(file)
    windows_path = re.match(r"^[A-Za-z]:[\\/]", source) is not None
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", source) and not re.match(
        r"^[A-Za-z]:[\\/]", source
    ):
        raise OpenApiImportError(
            "<input>", "#", "Expected a local path, not a URL"
        )
    suffix = (
        Path(source).suffix
        if not windows_path
        else Path(source.replace("\\", "/")).suffix
    ).lower()
    if suffix not in {".json", ".yaml", ".yml"}:
        raise OpenApiImportError(source, "#", "Expected .json, .yaml or .yml")
    return OpenApiDocument(source, _decode(source, suffix, _read_text(source)))
