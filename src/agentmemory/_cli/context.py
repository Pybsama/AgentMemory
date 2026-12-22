import sqlite3
from pathlib import Path
from typing import Annotated

import typer

from ..conflicts import ConflictPeers, conflict_reason
from ..database.store import find_git_project_id
from ..evidence import DecisionEvidence, GitCheckout, capture_evidence, current_checkout, review_reasons
from ..project import GitProject, ProjectResolutionError, resolve_git_project


DatabaseOption = Annotated[
    Path | None,
    typer.Option("--db", envvar="AGENTMEMORY_DB", help="Override the shared SQLite database path."),
]
ProjectOption = Annotated[
    str | None,
    typer.Option("--project", help="Explicit project ID. Defaults to the current Git worktree."),
]
EvidenceOption = Annotated[
    list[Path] | None,
    typer.Option("--evidence", help="Source file relative to the current directory. Repeat to add files."),
]
DecisionKeyOption = Annotated[str | None, typer.Option("--key", help="Shared decision key.")]
DecisionValueOption = Annotated[str | None, typer.Option("--value", help="Comparable decision value.")]


def _project_scope(project: str | None) -> str | GitProject:
    if project is not None:
        if not project.strip() or project.startswith("git:"):
            typer.echo("Use a non-empty project ID outside the reserved git: namespace.", err=True)
            raise typer.Exit(code=2)
        return project

    try:
        return resolve_git_project(Path.cwd())
    except (ProjectResolutionError, OSError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from error


def _existing_project_id(connection: sqlite3.Connection, scope: str | GitProject) -> str:
    if isinstance(scope, str):
        return scope
    project_id = find_git_project_id(connection, scope)
    if project_id is None:
        raise LookupError("Project has no saved decisions.")
    return project_id


def _capture_sources(paths: list[Path] | None) -> DecisionEvidence | None:
    if not paths:
        return None
    try:
        return capture_evidence(Path.cwd(), paths)
    except (OSError, ProjectResolutionError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=2) from error


def _read_checkout() -> GitCheckout | None:
    try:
        return current_checkout(Path.cwd())
    except (OSError, ProjectResolutionError):
        return None


def _review(checkout: GitCheckout | None, evidence: DecisionEvidence) -> list[str]:
    if checkout is None:
        return ["Current Git worktree could not be verified."]
    try:
        return review_reasons(checkout, evidence)
    except ProjectResolutionError:
        return ["Current Git history could not be verified."]


def decision_review_details(
    checkout: GitCheckout | None, evidence: DecisionEvidence | None, peers: ConflictPeers,
) -> tuple[list[str], int, bool]:
    reasons = _review(checkout, evidence) if evidence is not None else []
    if reasons:
        return reasons, len(reasons), False
    conflict = conflict_reason(peers, lambda item: _review(checkout, item))
    if conflict:
        return [conflict], 0, True
    return [], 0, False


def decision_review(
    checkout: GitCheckout | None, evidence: DecisionEvidence | None, peers: ConflictPeers,
) -> list[str]:
    return decision_review_details(checkout, evidence, peers)[0]


def _show_provenance(evidence: DecisionEvidence) -> None:
    typer.echo(f"Git commit: {evidence.commit}")
    for path, _ in evidence.files:
        typer.echo(f"Source: {path!r}")
