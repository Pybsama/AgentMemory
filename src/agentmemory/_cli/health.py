import json
from pathlib import Path

import typer

from ..dashboard.data import Dashboard
from ..health.analyzer import analyze
from ..project import ProjectResolutionError, default_database_path
from .context import DatabaseOption, ProjectOption, _project_scope


def health(
    db: DatabaseOption = None,
    project: ProjectOption = None,
    as_json: bool = typer.Option(False, "--json"),
    fail_on_violation: bool = typer.Option(
        False, "--fail-on-violation", help="Exit with code 3 when any Decision Guardrail reports a violation."
    ),
):
    """Review memory health without changing project records."""
    memory = Dashboard(Path.cwd(), _project_scope(project), (db or default_database_path()).resolve())
    try:
        report = analyze(memory)
    except (OSError, ProjectResolutionError) as exc:
        typer.echo("Project unavailable.", err=True)
        raise typer.Exit(1) from exc
    if as_json:
        typer.echo(json.dumps(report))
    else:
        typer.echo(f"Memory health: {report['status']} | {report['active']} active decisions")
        for check in report["checks"]:
            samples = ", ".join("/".join(ids) for ids in check["examples"])
            typer.echo(f"[{check['severity']}] {check['code']} ({check['count']})  {check['message']}")
            if samples:
                typer.echo("  IDs: " + samples)
    if report["status"] == "critical":
        raise typer.Exit(1)
    if fail_on_violation and any(
        check["code"].startswith("guardrail:") and check.get("outcome") == "violation"
        for check in report["checks"]
    ):
        raise typer.Exit(3)
