import json
import sys
from enum import Enum
from pathlib import Path

import typer

from .._mcp.launch import server_args, uvx_executable, uvx_server_args
from ..client_config import (
    SetupError,
    preview_client_registration,
    preview_client_removal,
    register_client,
    remove_client,
    worktree_root,
)
from ..diagnostics import installation_checks
from ..embedding_model import SemanticSearchError, download_model
from ..project import default_database_path
from .context import DatabaseOption
from .doctor import report_checks


class Client(str, Enum):
    codex = "codex"
    claude = "claude"
    cursor = "cursor"
    vscode = "vscode"


def _resolve_launch(root: Path, database: Path | None, *, use_uvx: bool) -> tuple[str, list[str]]:
    if not use_uvx:
        return sys.executable, server_args(root, database)
    command = uvx_executable()
    if command is None:
        raise SetupError("uvx was not found on PATH. Install uv or omit --uvx to register the current Python executable.")
    return command, uvx_server_args(root, database)


def setup(
    client: Client = typer.Option(..., "--client", help="Local coding agent to configure."),
    worktree: Path = typer.Option(Path("."), "--worktree", help="Target project's Git worktree."),
    db: DatabaseOption = None,
    semantic: bool = typer.Option(False, "--semantic", help="Prepare and verify the optional local model."),
    uvx: bool = typer.Option(False, "--uvx", help="Register MCP via uvx with isolated Python startup."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview the resolved registration without writing files."),
    remove: bool = typer.Option(False, "--remove", help="Remove AgentMemory's MCP registration for this client."),
) -> None:
    """Set up a worktree's MCP registration and run local diagnostics."""
    if remove and (semantic or uvx):
        typer.echo("Cannot combine --remove with --semantic or --uvx.", err=True)
        raise typer.Exit(code=2)
    try:
        root = worktree_root(worktree)
        if remove:
            if dry_run:
                config, would_remove = preview_client_removal(client.value, root)
                if would_remove:
                    typer.echo(f"[DRY RUN] Would remove AgentMemory from {config}")
                else:
                    typer.echo(f"[DRY RUN] No AgentMemory registration found in {config}")
                typer.echo("No configuration or Git exclude files were modified.")
                return
            config, removed = remove_client(client.value, root)
            if removed:
                typer.echo(f"Removed AgentMemory from {config}")
            else:
                typer.echo(f"No AgentMemory registration found in {config}")
            return

        database = (db or default_database_path()).resolve()
        explicit_db = database if db is not None else None
        command, arguments = _resolve_launch(root, explicit_db, use_uvx=uvx)

        if dry_run:
            config, would_change = preview_client_registration(client.value, root, command, arguments)
            action = "Would register" if would_change else "Already matches existing registration for"
            typer.echo(f"[DRY RUN] {action} AgentMemory in {config}")
            typer.echo(f"Command: {command}")
            typer.echo(f"Args: {json.dumps(arguments, ensure_ascii=False)}")
            typer.echo("No configuration or Git exclude files were modified.")
            return

        if semantic:
            download_model()

        report_checks(installation_checks(root, database, semantic=semantic, mcp=True))
        config, changed = register_client(client.value, root, command, arguments)
    except (SetupError, SemanticSearchError, OSError, RuntimeError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from error

    action = "Registered" if changed else "Verified existing registration for"
    typer.echo(f"{action} AgentMemory in {config}")
    typer.echo("Reload the project session to use AgentMemory and approve the server if prompted.")
