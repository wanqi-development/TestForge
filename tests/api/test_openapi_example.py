"""Smoke test for the documented local OpenAPI CLI example."""

import json
from pathlib import Path

from typer.testing import CliRunner

from testforge.api.cli import app

_RUNNER = CliRunner()
_EXAMPLE = Path(__file__).parents[2] / "examples" / "openapi.yaml"


def test_example_selects_only_users_operations() -> None:
    """The documented scope includes its literal template descendants."""
    result = _RUNNER.invoke(
        app,
        ["generate-api-tests", "--openapi", str(_EXAMPLE), "--scope", "/users"],
    )
    assert result.exit_code == 0, result.output
    output = json.loads(result.stdout)
    assert output["status"] == "awaiting_review"
    assert [(op["method"], op["path"]) for op in output["api_specs"]] == [
        ("GET", "/users"),
        ("GET", "/users/{id}"),
    ]


def test_example_rejects_nonmatching_literal_scope() -> None:
    """A concrete path is not a match for the example's template."""
    result = _RUNNER.invoke(
        app,
        [
            "generate-api-tests",
            "--openapi",
            str(_EXAMPLE),
            "--scope",
            "/users/42",
        ],
    )
    assert result.exit_code == 1, result.output
    output = json.loads(result.stdout)
    assert output["status"] == "failed"
    assert "[scope/0]: Scope matched no API operations" in result.stdout
    assert "review" not in output
