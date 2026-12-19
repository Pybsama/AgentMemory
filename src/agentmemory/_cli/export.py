import json
import sqlite3
from contextlib import contextmanager, nullcontext, redirect_stderr
from io import StringIO
from pathlib import Path

import typer

from ..error_memory import search_errors
from ..exporters import PORTABLE_SCHEMA_VERSION, Format, renderer, write_export, write_portable_export
from ..importers import ImportValidationError, import_portable_bundle, load_portable_bundle
from ..portable import PortableValidationError
from ..project import default_database_path
from ..secret_filter import SecretDetectedError
from ..storage import decision_search_match, list_search_documents
from .context import DatabaseOption, ProjectOption, _project_scope, _read_checkout, decision_review
from .plugins import project_key
from ..plugins.registry import export_renderer
from .recall import _memory


@contextmanager
def _export_errors(as_json: bool):
    code = 1
    try:
        # The shared project and memory helpers print diagnostics before raising Exit.
        with redirect_stderr(StringIO()) if as_json else nullcontext():
            yield
        return
    except typer.Exit as error:
        if not as_json:
            raise
        code = error.exit_code
        message = "Could not access project memory."
    except SecretDetectedError:
        message = "Potential secret detected. Export cancelled."
    except FileExistsError:
        message = "Output already exists. Choose a new path."
    except PortableValidationError as error:
        code = 2
        message = f"{error} Use agentmemory backup for a full database copy."
    except ValueError as error:
        code = 2
        message = "Invalid export options or data." if as_json else str(error)
    except (OSError, sqlite3.Error):
        message = "Could not read the plugin or write the export."
    typer.echo(json.dumps({"error": message}) if as_json else message, err=not as_json)
    raise typer.Exit(code)


def export(
    output: Path = typer.Option(..., "--output", help="New local file to create."),
    output_format: Format | None = typer.Option(None, "--format", help="Built-in format. Defaults to Markdown."),
    plugin: Path | None = typer.Option(None, "--plugin", help="Local TOML export template."),
    installed: str | None = typer.Option(None, "--installed", help="Enabled project export plugin."),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON summary."),
    db: DatabaseOption = None,
    project: ProjectOption = None,
):
    """Export current project decisions, omitting archived records and those needing review."""
    with _export_errors(as_json):
        if sum(value is not None for value in (output_format, plugin, installed)) > 1:
            raise ValueError("Choose one of --format, --plugin or --installed.")
        if output_format == Format.portable:
            with _memory(db, project) as (connection, project_id):
                documents = list_search_documents(connection, project_id, archived=False)
                matches = [
                    decision_search_match(connection, project_id, {"id": key, "title": title, "body": body})
                    for key, title, body in documents
                ]
                has_positions = (
                    connection.execute(
                        "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'decision_positions'"
                    ).fetchone()
                    is not None
                )
                positions: dict[int, tuple[str | None, str | None]] = {}
                if has_positions:
                    for did, d_key, d_val in connection.execute(
                        "SELECT decision_id, decision_key, decision_value FROM decision_positions "
                        "WHERE project_id = ? AND revision_number = 0",
                        (project_id,),
                    ).fetchall():
                        positions[did] = (d_key, d_val)
                errors = search_errors(connection, project_id)
            checkout = _read_checkout() if any(evidence or peers for _, evidence, peers in matches) else None
            eligible_decisions = []
            for record, evidence, peers in matches:
                if not decision_review(checkout, evidence, peers):
                    d_key, d_val = positions.get(int(record["id"]), (None, None))
                    eligible_decisions.append(
                        {
                            "title": record["title"],
                            "body": record["body"],
                            "decision_key": d_key,
                            "decision_value": d_val,
                        }
                    )
            summary = write_portable_export(output, eligible_decisions, errors)
            skipped = len(documents) - int(summary["decisions"])
            if as_json:
                created = bool(summary["decisions"] or summary["errors"])
                typer.echo(json.dumps({
                    "format": "portable",
                    "schema_version": PORTABLE_SCHEMA_VERSION,
                    "decisions": summary["decisions"],
                    "errors": summary["errors"],
                    "skipped_review": skipped,
                    "created": created,
                    "digest": summary["digest"] if created else None,
                }))
                return
            typer.echo(
                f"Exported {summary['decisions']} decisions and {summary['errors']} errors "
                f"(portable schema v1, sha256 {summary['digest'][:12]}). "
                f"Skipped {skipped} needing review."
            )
            if not summary["decisions"] and not summary["errors"]:
                typer.echo("No file created.")
            return

        render = (export_renderer(project_key(db, project), installed)
                  if installed is not None else renderer(output_format, plugin))
        with _memory(db, project) as (connection, project_id):
            documents = list_search_documents(connection, project_id, archived=False)
            matches = [
                decision_search_match(connection, project_id, {"id": key, "title": title, "body": body})
                for key, title, body in documents
            ]
        checkout = _read_checkout() if any(evidence or peers for _, evidence, peers in matches) else None
        eligible = (
            record for record, evidence, peers in matches if not decision_review(checkout, evidence, peers)
        )
        count = write_export(output, eligible, render)
    if as_json:
        mode = (output_format or Format.markdown).value
        if installed is not None:
            mode = "installed"
        elif plugin is not None:
            mode = "plugin"
        typer.echo(json.dumps({
            "format": mode, "decisions": count, "skipped_review": len(documents) - count, "created": bool(count),
        }))
        return
    typer.echo(f"Exported {count} decisions. Skipped {len(documents) - count} needing review.")
    if not count:
        typer.echo("No file created.")


def import_memory(
    source: Path = typer.Argument(..., help="Portable JSON bundle created with export --format portable."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview import without creating or modifying the database."),
    yes: bool = typer.Option(False, "--yes", help="Confirm writing imported records into the active project."),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
    db: DatabaseOption = None,
    project: ProjectOption = None,
):
    """Validate and import a portable AgentMemory bundle into the active project scope."""
    try:
        bundle = load_portable_bundle(source)
        scope = _project_scope(project)
        database = (db or default_database_path()).resolve()
        if not dry_run and not yes:
            if as_json:
                typer.echo(json.dumps({"error": "Pass --yes to apply import in JSON mode, or use --dry-run."}))
                raise typer.Exit(2)
            typer.confirm(
                f"Import up to {len(bundle['decisions'])} decision(s) and {len(bundle['errors'])} error(s) "
                "into the active project?",
                abort=True,
            )
        result = import_portable_bundle(
            database,
            scope,
            bundle,
            dry_run=dry_run,
            create_parent=db is None,
        )
    except SecretDetectedError:
        message = "Potential secret detected. Import cancelled."
        typer.echo(json.dumps({"error": message}) if as_json else message, err=not as_json)
        raise typer.Exit(1) from None
    except ImportValidationError as error:
        message = str(error)
        typer.echo(json.dumps({"error": message}) if as_json else message, err=not as_json)
        raise typer.Exit(2) from error
    except ValueError as error:
        message = str(error)
        typer.echo(json.dumps({"error": message}) if as_json else message, err=not as_json)
        raise typer.Exit(2) from error
    except (OSError, sqlite3.Error):
        message = "Could not import the portable bundle."
        typer.echo(json.dumps({"error": message}) if as_json else message, err=not as_json)
        raise typer.Exit(1) from None

    if as_json:
        typer.echo(json.dumps(result, ensure_ascii=True))
        return
    if dry_run:
        typer.echo(
            f"Dry run (no changes written): {result['new_decisions']} new decisions, "
            f"{result['new_errors']} new errors, "
            f"{result['skipped_duplicate_decisions']} duplicate decisions, "
            f"{result['skipped_duplicate_errors']} duplicate errors, "
            f"{result['conflict_count']} conflicts."
        )
    else:
        typer.echo(
            f"Imported {result['imported_decisions']} decisions and {result['imported_errors']} errors. "
            f"Skipped {result['skipped_duplicate_decisions']} duplicate decisions, "
            f"{result['skipped_duplicate_errors']} duplicate errors, "
            f"and {result['conflict_count']} conflicts."
        )
