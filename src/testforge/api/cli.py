"""Local command-line interface for the offline workflow."""

import json
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError

from testforge.domain.models import (
    ApiTestTask,
    ReviewAction,
    ReviewDecision,
    WorkflowStatus,
)
from testforge.domain.openapi import OpenApiImportError
from testforge.service.application import ApiTestService
from testforge.service.openapi_scope import validate_openapi_scopes

app = typer.Typer(no_args_is_help=True, pretty_exceptions_show_locals=False)


@app.callback()
def root() -> None:
    """TestForge API testing workflow."""


def _check_openapi_scope(scope: object, source: str) -> None:
    if not isinstance(scope, list) or not scope:
        raise typer.BadParameter("Expected a non-empty scope list")
    if not all(isinstance(value, str) for value in scope):
        raise typer.BadParameter("Expected a string for every scope item")
    try:
        validate_openapi_scopes(scope, source)
    except OpenApiImportError as error:
        raise typer.BadParameter(str(error)) from None


def _task(
    objective: str | None,
    scope: list[str] | None,
    task_id: str | None,
    task_file: Path | None,
    *,
    importing: bool = False,
) -> ApiTestTask:
    if task_file is not None:
        if any(value is not None for value in (objective, scope, task_id)):
            raise typer.BadParameter(
                "--task-file cannot be combined with task options"
            )
        try:
            text = task_file.read_text(encoding="utf-8")
            if not importing:
                return ApiTestTask.model_validate_json(text)
            payload = json.loads(text)
            if isinstance(payload, dict):
                payload.setdefault("scope", ["/"])
                _check_openapi_scope(payload["scope"], str(task_file))
            return ApiTestTask.model_validate(payload)
        except (OSError, ValueError) as error:
            raise typer.BadParameter(
                "Could not read a valid task JSON file"
            ) from error
    if importing:
        if scope is None:
            scope = ["/"]
        _check_openapi_scope(scope, "--scope")
        if objective is None:
            objective = "Review the imported API operations"
    elif objective is None and not scope:
        objective, scope = "Check the offline health endpoint", ["/health"]
    elif objective is None or not scope:
        raise typer.BadParameter(
            "--objective and --scope must be supplied together"
        )
    default_task_id = "openapi-import" if importing else "offline-demo"
    try:
        return ApiTestTask(
            task_id=task_id if task_id is not None else default_task_id,
            objective=objective,
            scope=scope,
        )
    except ValidationError as error:
        raise typer.BadParameter(
            "Task ID, objective and scope must be non-empty"
        ) from error


def _decision(
    action: ReviewAction | None, edited_cases: Path | None
) -> ReviewDecision | None:
    if action is not ReviewAction.EDIT:
        if edited_cases is not None:
            raise typer.BadParameter("--edited-cases requires --resume edit")
        return ReviewDecision(action=action) if action is not None else None
    if edited_cases is None:
        raise typer.BadParameter("--resume edit requires --edited-cases")
    try:
        return ReviewDecision.model_validate(
            {
                "action": action,
                "edited_cases": json.loads(
                    edited_cases.read_text(encoding="utf-8")
                ),
            }
        )
    except (OSError, ValueError) as error:
        raise typer.BadParameter(
            "Could not read a valid edited case list"
        ) from error


@app.command()
def generate_api_tests(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    objective: Annotated[
        str | None, typer.Option(help="Task objective.")
    ] = None,
    scope: Annotated[
        list[str] | None, typer.Option(help="Scope item; repeatable.")
    ] = None,
    task_id: Annotated[
        str | None, typer.Option(help="Task and checkpoint ID.")
    ] = None,
    task_file: Annotated[
        Path | None, typer.Option(help="Read a task from JSON.")
    ] = None,
    openapi: Annotated[
        str | None, typer.Option(help="Import a local OpenAPI JSON/YAML file.")
    ] = None,
    resume: Annotated[
        ReviewAction | None, typer.Option(help="Review in the same invocation.")
    ] = None,
    edited_cases: Annotated[
        Path | None, typer.Option(help="JSON case array for edit.")
    ] = None,
) -> None:
    """Review an offline demo or the operations from a local OpenAPI file."""
    importing = openapi is not None
    task = _task(objective, scope, task_id, task_file, importing=importing)
    decision = _decision(resume, edited_cases)
    service = (
        ApiTestService()
        if openapi is None
        else ApiTestService.for_openapi(openapi)
    )
    status = service.start(task)
    request = service.pending_review(task.task_id)
    if request is not None and decision is not None:
        status = service.resume(task.task_id, decision)
        request = service.pending_review(task.task_id)
    output: dict[str, object] = {
        "task_id": task.task_id,
        "status": status.value,
    }
    if importing:
        output.update(service.analysis(task.task_id))
    if request is not None:
        output["review"] = request
    result = service.result(task.task_id)
    if result is not None:
        output["result"] = result.model_dump(mode="json", exclude_none=True)
    typer.echo(json.dumps(output, ensure_ascii=False))
    if importing and status is WorkflowStatus.FAILED:
        raise typer.Exit(code=1)
    if request is not None:
        typer.echo(
            "In-memory checkpoint: rerun with --resume approve or reject to "
            "start and review a new run in one invocation.",
            err=True,
        )


def main() -> None:
    """Run the command-line application."""
    app()
