"""Validated, transactional import for versioned AgentMemory portable bundles."""

from __future__ import annotations

import hmac
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from .conflicts import DecisionPosition
from .database.decision_duplicates import find_exact_active_decision
from .database.store import find_git_project_id, register_git_project
from .error_memory import initialize_errors, save_error
from .portable import (
    MAX_IMPORT_BYTES,
    MAX_IMPORT_RECORDS as MAX_IMPORT_RECORDS,
    PORTABLE_FORMAT,
    PORTABLE_SCHEMA_VERSION,
    PortableValidationError as ImportValidationError,
    check_count,
    check_size,
    clean_decision,
    clean_error,
    compute_portable_digest,
)
from .project import GitProject
from .storage import add_decision, initialize_storage

_TOP_KEYS = frozenset({"format", "schema_version", "exported_at", "records", "integrity"})


def load_portable_bundle(source: Path) -> dict:
    """Read and validate a portable JSON bundle (size, schema, SHA-256 digest, secrets)."""
    if source.is_symlink() or not source.is_file():
        raise ImportValidationError("Choose a regular local portable JSON file (symlinks are not allowed).")

    with source.open("rb") as stream:
        raw = stream.read(MAX_IMPORT_BYTES + 1)
    check_size(len(raw))

    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise ImportValidationError("Invalid UTF-8 JSON portable bundle.") from exc

    if not isinstance(data, dict) or not set(data) <= _TOP_KEYS:
        raise ImportValidationError("Unexpected top-level fields in portable bundle.")
    if data.get("format") != PORTABLE_FORMAT:
        raise ImportValidationError(f"Unsupported portable format (expected {PORTABLE_FORMAT}).")
    if type(data.get("schema_version")) is not int or data["schema_version"] != PORTABLE_SCHEMA_VERSION:
        raise ImportValidationError(
            f"Unsupported schema_version (expected {PORTABLE_SCHEMA_VERSION})."
        )

    records = data.get("records")
    if not isinstance(records, dict) or set(records) != {"decisions", "errors"}:
        raise ImportValidationError("Bundle records must contain decisions and errors arrays.")
    raw_decisions = records["decisions"]
    raw_errors = records["errors"]
    if not isinstance(raw_decisions, list) or not isinstance(raw_errors, list):
        raise ImportValidationError("Bundle decisions and errors must be JSON arrays.")
    check_count(len(raw_decisions) + len(raw_errors))

    integrity = data.get("integrity")
    if not isinstance(integrity, dict) or integrity.get("algorithm") != "sha256":
        raise ImportValidationError("Bundle integrity block must specify algorithm sha256.")
    supplied_digest = integrity.get("digest")
    if not isinstance(supplied_digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", supplied_digest):
        raise ImportValidationError("Bundle integrity digest must be a 64-character SHA-256 hex string.")
    try:
        expected_digest = compute_portable_digest(records)
    except (UnicodeError, RecursionError) as exc:
        raise ImportValidationError("Invalid portable record encoding or nesting.") from exc
    if not hmac.compare_digest(supplied_digest.lower(), expected_digest):
        raise ImportValidationError("Integrity checksum mismatch. The portable bundle may be corrupted or modified.")

    return {
        "format": PORTABLE_FORMAT,
        "schema_version": PORTABLE_SCHEMA_VERSION,
        "digest": expected_digest,
        "decisions": [clean_decision(item, i) for i, item in enumerate(raw_decisions, 1)],
        "errors": [clean_error(item, i) for i, item in enumerate(raw_errors, 1)],
    }


def _existing_state(connection: sqlite3.Connection | None, project_id: str | None) -> dict:
    """Collect active decisions and error pairs for the target project (read-only)."""
    state = {
        "exact_decisions": set(),
        "key_values": {},  # decision_key -> set[decision_value]
        "title_bodies": {},  # casefolded title -> set[body]
        "exact_errors": set(),
        "error_solutions": {},  # error -> set[solution]
    }
    if connection is None or not project_id:
        return state

    has_decisions = connection.execute(
        "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'decisions'"
    ).fetchone()
    if has_decisions:
        has_archives = connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'decision_archives'"
        ).fetchone()
        has_positions = connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'decision_positions'"
        ).fetchone()
        archive_clause = (
            "AND NOT EXISTS (SELECT 1 FROM decision_archives AS a WHERE a.project_id = d.project_id AND a.decision_id = d.id)"
            if has_archives
            else ""
        )
        if has_positions:
            rows = connection.execute(
                f"""
                SELECT d.title, d.body, p.decision_key, p.decision_value
                FROM decisions AS d
                LEFT JOIN decision_positions AS p
                  ON p.project_id = d.project_id AND p.decision_id = d.id AND p.revision_number = 0
                WHERE d.project_id = ? {archive_clause}
                """,
                (project_id,),
            ).fetchall()
        else:
            rows = [
                (t, b, None, None)
                for t, b in connection.execute(
                    f"SELECT d.title, d.body FROM decisions AS d WHERE d.project_id = ? {archive_clause}",
                    (project_id,),
                ).fetchall()
            ]
        for title, body, d_key, d_val in rows:
            state["exact_decisions"].add((title, body, d_key, d_val))
            state["title_bodies"].setdefault(title.casefold(), set()).add(body)
            if d_key is not None and d_val is not None:
                state["key_values"].setdefault(d_key, set()).add(d_val)

    has_errors = connection.execute(
        "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'error_memory'"
    ).fetchone()
    if has_errors:
        for err, sol in connection.execute(
            "SELECT error, solution FROM error_memory WHERE project_id = ?", (project_id,)
        ).fetchall():
            state["exact_errors"].add((err, sol))
            state["error_solutions"].setdefault(err, set()).add(sol)

    return state


def _classify_records(bundle: dict, state: dict) -> dict:
    """Partition incoming records into new, exact duplicates, and conflicts (never overwriting)."""
    seen_decisions = set(state["exact_decisions"])
    key_values = {k: set(v) for k, v in state["key_values"].items()}
    title_bodies = {k: set(v) for k, v in state["title_bodies"].items()}
    seen_errors = set(state["exact_errors"])
    error_solutions = {k: set(v) for k, v in state["error_solutions"].items()}

    new_decisions: list[dict] = []
    dup_decisions = 0
    conflicts: list[dict] = []

    for idx, item in enumerate(bundle["decisions"], start=1):
        sig = (item["title"], item["body"], item["decision_key"], item["decision_value"])
        if sig in seen_decisions:
            dup_decisions += 1
            continue
        d_key = item["decision_key"]
        d_val = item["decision_value"]
        if d_key is not None and d_val is not None:
            existing_vals = key_values.get(d_key, set())
            if existing_vals and d_val not in existing_vals:
                conflicts.append(
                    {
                        "kind": "decision",
                        "index": idx,
                        "reason": "decision_key_conflict",
                        "decision_key": d_key,
                        "incoming_value": d_val,
                        "existing_values": sorted(existing_vals),
                        "title": item["title"],
                    }
                )
                continue
        title_key = item["title"].casefold()
        existing_bodies = title_bodies.get(title_key, set())
        if existing_bodies and item["body"] not in existing_bodies:
            conflicts.append(
                {
                    "kind": "decision",
                    "index": idx,
                    "reason": "title_conflict",
                    "title": item["title"],
                }
            )
            continue
        seen_decisions.add(sig)
        title_bodies.setdefault(title_key, set()).add(item["body"])
        if d_key is not None and d_val is not None:
            key_values.setdefault(d_key, set()).add(d_val)
        new_decisions.append(item)

    new_errors: list[dict] = []
    dup_errors = 0
    for idx, item in enumerate(bundle["errors"], start=1):
        sig = (item["error"], item["solution"])
        if sig in seen_errors:
            dup_errors += 1
            continue
        existing_sols = error_solutions.get(item["error"], set())
        if existing_sols and item["solution"] not in existing_sols:
            conflicts.append(
                {
                    "kind": "error",
                    "index": idx,
                    "reason": "error_solution_conflict",
                    "error": item["error"],
                }
            )
            continue
        seen_errors.add(sig)
        error_solutions.setdefault(item["error"], set()).add(item["solution"])
        new_errors.append(item)

    return {
        "new_decisions": new_decisions,
        "new_errors": new_errors,
        "skipped_duplicate_decisions": dup_decisions,
        "skipped_duplicate_errors": dup_errors,
        "conflicts": conflicts,
    }


def import_portable_bundle(
    database: Path,
    project_scope: GitProject | str,
    bundle: dict,
    *,
    dry_run: bool = True,
    create_parent: bool = False,
    _on_before_commit=None,
) -> dict:
    """Preview (--dry-run, zero DB writes/creation) or atomically import a validated portable bundle."""
    if dry_run:
        if not database.exists():
            plan = _classify_records(bundle, _existing_state(None, None))
        else:
            with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as conn:
                pid = (
                    find_git_project_id(conn, project_scope)
                    if isinstance(project_scope, GitProject)
                    else project_scope
                )
                plan = _classify_records(bundle, _existing_state(conn, pid))
        return {
            "dry_run": True,
            "applied": False,
            "format": bundle["format"],
            "schema_version": bundle["schema_version"],
            "digest": bundle["digest"],
            "new_decisions": len(plan["new_decisions"]),
            "new_errors": len(plan["new_errors"]),
            "skipped_duplicate_decisions": plan["skipped_duplicate_decisions"],
            "skipped_duplicate_errors": plan["skipped_duplicate_errors"],
            "conflict_count": len(plan["conflicts"]),
            "conflicts": plan["conflicts"],
        }

    if create_parent:
        database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)

    # Use isolation_level=None for one explicit atomic BEGIN IMMEDIATE / COMMIT / ROLLBACK transaction.
    with closing(sqlite3.connect(database, isolation_level=None)) as conn:
        initialize_storage(conn)
        initialize_errors(conn)
        conn.execute("BEGIN IMMEDIATE")
        try:
            pid = (
                register_git_project(conn, project_scope)
                if isinstance(project_scope, GitProject)
                else project_scope
            )
            plan = _classify_records(bundle, _existing_state(conn, pid))

            imported_decision_ids: list[int] = []
            for item in plan["new_decisions"]:
                pos = (
                    DecisionPosition(item["decision_key"], item["decision_value"])
                    if item["decision_key"] is not None and item["decision_value"] is not None
                    else None
                )
                if find_exact_active_decision(
                    conn,
                    project_id=pid,
                    title=item["title"],
                    body=item["body"],
                    evidence=None,
                    position=pos,
                ) is not None:
                    plan["skipped_duplicate_decisions"] += 1
                    continue
                new_id = add_decision(
                    conn,
                    project_id=pid,
                    title=item["title"],
                    body=item["body"],
                    decision_key=item["decision_key"],
                    decision_value=item["decision_value"],
                )
                imported_decision_ids.append(new_id)

            imported_error_ids: list[int] = []
            for item in plan["new_errors"]:
                err_id = save_error(conn, pid, item["error"], item["solution"])
                imported_error_ids.append(err_id)

            if _on_before_commit is not None:
                _on_before_commit(conn)

            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

    return {
        "dry_run": False,
        "applied": True,
        "format": bundle["format"],
        "schema_version": bundle["schema_version"],
        "digest": bundle["digest"],
        "imported_decisions": len(imported_decision_ids),
        "imported_errors": len(imported_error_ids),
        "skipped_duplicate_decisions": plan["skipped_duplicate_decisions"],
        "skipped_duplicate_errors": plan["skipped_duplicate_errors"],
        "conflict_count": len(plan["conflicts"]),
        "conflicts": plan["conflicts"],
    }
