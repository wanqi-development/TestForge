"""Read explicitly selected local OpenAPI files using safe decoders."""

import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

import yaml

from testforge.domain.openapi import OpenApiImportError


@dataclass(frozen=True)
class OpenApiDocument:
    """Decoded document and its local source label."""

    source: str
    data: object


def _open_nonblocking(path: str, flags: int) -> int:
    # Check the descriptor before reading, even if the path changes on open.
    return os.open(path, flags | os.O_NONBLOCK)


def _read_text(source: str) -> str:
    try:
        with open(
            source, encoding="utf-8-sig", opener=_open_nonblocking
        ) as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                raise OpenApiImportError(source, "#", "Expected a regular file")
            return file.read()
    except UnicodeError:
        raise OpenApiImportError(source, "#", "Expected UTF-8 text") from None
    except OpenApiImportError:
        raise
    except (OSError, ValueError):
        raise OpenApiImportError(
            source, "#", "Cannot read local file"
        ) from None


def _decode(source: str, suffix: str, text: str) -> object:
    try:
        return json.loads(text) if suffix == ".json" else yaml.safe_load(text)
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
    except (RecursionError, ValueError):
        raise OpenApiImportError(
            source, "#", "Cannot decode document"
        ) from None


def read_openapi_document(file: str | Path) -> OpenApiDocument:
    """Read a regular UTF-8 JSON or YAML file without resolving references."""
    source = str(file)
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", source):
        raise OpenApiImportError(
            "<input>", "#", "Expected a local path, not a URL"
        )
    suffix = Path(source).suffix.lower()
    if suffix not in {".json", ".yaml", ".yml"}:
        raise OpenApiImportError(source, "#", "Expected .json, .yaml or .yml")
    return OpenApiDocument(source, _decode(source, suffix, _read_text(source)))
