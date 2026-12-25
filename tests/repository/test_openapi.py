"""Local input boundary tests for the OpenAPI repository."""

import json
from pathlib import Path

import pytest

from testforge.domain.openapi import OpenApiImportError
from testforge.repository import openapi as repository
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


def test_limits_input_size(tmp_path: Path):
    """Oversized local files are stopped before full decoding."""
    path = tmp_path / "large.json"
    path.write_text(" " * (16 * 1024 * 1024 + 1), encoding="utf-8")
    with pytest.raises(OpenApiImportError, match="exceeds size limit"):
        read_openapi_document(path)


def test_yaml_12_keeps_legacy_words_as_strings(tmp_path: Path):
    """YAML 1.2 decodes on/off and yes/no as strings like JSON values."""
    path = tmp_path / "words.yaml"
    path.write_text(
        "openapi: 3.1.1\ninfo: {title: on, version: yes}\npaths: {}\n",
        encoding="utf-8",
    )
    data = read_openapi_document(path).data
    assert isinstance(data, dict)
    assert data["info"] == {"title": "on", "version": "yes"}


def test_yaml_nesting_limit(tmp_path: Path):
    """Excessive YAML nesting is rejected before object construction."""
    path = tmp_path / "nested.yaml"
    path.write_text("x: " + "[" * 101 + "0" + "]" * 101, encoding="utf-8")
    with pytest.raises(OpenApiImportError, match="nesting limit"):
        read_openapi_document(path)


def test_windows_path_suffix_and_url_rejection(monkeypatch, tmp_path: Path):
    """Windows drive paths are accepted while URL schemes remain rejected."""
    actual = tmp_path / "api.yaml"
    actual.write_text("openapi: 3.1.0\n", encoding="utf-8")
    monkeypatch.setattr(
        repository, "_read_text", lambda _source: "openapi: 3.1.0\n"
    )
    monkeypatch.setattr(
        repository.Path, "suffix", property(lambda _self: ".yaml")
    )
    document = repository.read_openapi_document(r"C:\fixtures\api.yaml")
    assert document.source == r"C:\fixtures\api.yaml"
    with pytest.raises(OpenApiImportError, match="not a URL"):
        repository.read_openapi_document("https://example.invalid/api.yaml")


@pytest.mark.parametrize(
    ("fixture", "budget_change", "reason"),
    [
        (("json", "[[[0]]]"), ("_MAX_DEPTH", 2), "JSON nesting limit exceeded"),
        (
            ("json", "[0, 1, 2, 3]"),
            ("_MAX_NODES", 4),
            "JSON node limit exceeded",
        ),
        (
            ("yaml", "[0, 1, 2, 3]"),
            ("_MAX_NODES", 4),
            "YAML node limit exceeded",
        ),
        (
            ("yaml", "a: &val 1\nb: [*val, *val]\n"),
            ("_MAX_ALIASES", 1),
            "YAML alias limit exceeded",
        ),
    ],
)
def test_decode_budgets_preserve_reason(
    tmp_path, monkeypatch, fixture, budget_change, reason
):
    """Report the exact budget exceeded before constructing objects."""
    suffix, text = fixture
    path = tmp_path / f"fixture.{suffix}"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(repository, *budget_change)

    def forbid_decode(_text, **_options):
        pytest.fail("Budget must be checked before decoding objects")

    decoder, method = (
        (json, "loads") if suffix == "json" else (repository.yaml, "load")
    )
    with monkeypatch.context() as patch:
        patch.setattr(decoder, method, forbid_decode)
        with pytest.raises(OpenApiImportError) as failure:
            read_openapi_document(path)
    assert failure.value.source == str(path)
    assert failure.value.location == "#"
    assert failure.value.reason == reason


def test_json_budget_counts_strings_once(tmp_path, monkeypatch):
    """Brackets, escaped quotes and delimiters in strings are not structure."""
    data = {"literal": r'{[[["\"}, : ]]]}'}
    path = tmp_path / "fixture.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(repository, "_MAX_DEPTH", 1)
    monkeypatch.setattr(repository, "_MAX_NODES", 3)
    assert read_openapi_document(path).data == data


def test_input_limit_counts_bytes(tmp_path, monkeypatch):
    """Files with multibyte UTF-8 text are limited by bytes, not characters."""
    path = tmp_path / "fixture.json"
    path.write_text('"字符"', encoding="utf-8")
    monkeypatch.setattr(repository, "_MAX_BYTES", 6)
    with pytest.raises(OpenApiImportError, match="exceeds size limit"):
        read_openapi_document(path)
