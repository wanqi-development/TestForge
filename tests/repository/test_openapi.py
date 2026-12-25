"""Local input boundary tests for the OpenAPI repository."""

from pathlib import Path

import pytest

from testforge.domain.openapi import OpenApiImportError
from testforge.repository.openapi import read_openapi_document


@pytest.mark.parametrize(
    ("name", "content", "reason"),
    [
        ("syntax.json", b"{", "Invalid JSON syntax"),
        ("syntax.yml", b"foo: [", "Invalid YAML syntax"),
        ("tag.yaml", b"field: !unknown value", "Invalid YAML syntax"),
        ("encoding.yaml", b"\xff", "Expected UTF-8"),
        ("format.txt", b"{}", "Expected .json"),
    ],
)
def test_rejects_invalid_files(tmp_path, name, content, reason):
    """Report file and reason without echoing any source content."""
    path = tmp_path / name
    path.write_bytes(content)
    with pytest.raises(OpenApiImportError, match=reason) as failure:
        read_openapi_document(path)
    assert failure.value.source == str(path)
    assert failure.value.location


def test_requires_existing_regular_local_file(tmp_path: Path):
    """Directories, missing files and URL inputs cannot be read."""
    missing = tmp_path / "missing.json"
    with pytest.raises(OpenApiImportError, match="Cannot read local file"):
        read_openapi_document(missing)
    directory = tmp_path / "folder.yaml"
    directory.mkdir()
    with pytest.raises(OpenApiImportError, match="regular file|Cannot read"):
        read_openapi_document(directory)
    with pytest.raises(OpenApiImportError, match="not a URL"):
        read_openapi_document("https://example.invalid/openapi.yaml")
