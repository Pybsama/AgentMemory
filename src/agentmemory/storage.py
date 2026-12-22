import json
import re
import sqlite3
from pathlib import Path

from .conflicts import (
    ConflictPeers,
    DecisionPosition,
    active_positions,
    get_position,
    normalize_key,
    normalize_value,
    write_position,
)
from .database.decision_duplicates import find_exact_active_decision
from .database.store import createDecision, initialize_storage
from .evidence import DecisionEvidence
from .priority import priorities, prioritize, priority_boost, priority_signals
from .retention import touch_decision
from .secret_filter import reject_credential_path, reject_secrets

_CURRENT_REVISION = """
    COALESCE((
        SELECT MAX(r.revision_number)
        FROM decision_revisions AS r
        WHERE r.project_id = d.project_id AND r.decision_id = d.id
    ), 0) + 1
"""
_HAS_ARCHIVE = """
    EXISTS (
        SELECT 1 FROM decision_archives AS a
        WHERE a.project_id = d.project_id AND a.decision_id = d.id
    )
"""

SearchMatch = tuple[dict[str, int | str], DecisionEvidence | None, ConflictPeers]
SearchDocument = tuple[int, str, str]


class RevisionConflictError(Exception):
    """The supplied decision revision has been superseded."""


def _validate_decision_input(
    project_id: str, title: str, body: str, evidence: DecisionEvidence | None
) -> None:
    reject_secrets(project_id, title, body)
    if evidence is not None:
        for path, _ in evidence.files:
            reject_credential_path(Path(path))


def add_decision(
    connection: sqlite3.Connection,
    *,
    project_id: str,
    title: str,
    body: str,
    evidence: DecisionEvidence | None = None,
    decision_key: str | None = None,
    decision_value: str | None = None,
) -> int:
    """Save a new decision or return the ID of an exact active match in this project."""
    _validate_decision_input(project_id, title, body, evidence)
    if (decision_key is None) != (decision_value is None):
        raise ValueError("A new decision position requires both a key and a value.")
    position = None
    if decision_key is not None and decision_value is not None:
        reject_secrets(decision_key)
        position = DecisionPosition(normalize_key(decision_key), normalize_value(decision_value))

    # Hold the writer lock across the lookup and insert, even when called outside the CLI or MCP.
    if not connection.in_transaction:
        connection.execute("BEGIN IMMEDIATE")
    existing_id = find_exact_active_decision(
        connection, project_id=project_id, title=title, body=body, evidence=evidence, position=position,
    )
    if existing_id is not None:
        touch_decision(connection, project_id, existing_id)
        return existing_id

    decision_id = createDecision(
        connection,
        project_id=project_id,
        title=title,
        body=body,
    )

    if decision_id is None:
        raise RuntimeError("SQLite did not return a decision ID.")

    if evidence is not None:
        _write_decision_evidence(connection, project_id, decision_id, evidence)
    if position is not None:
        write_position(connection, project_id, decision_id, position)
    touch_decision(connection, project_id, decision_id)
    return decision_id

def get_decision(
    connection: sqlite3.Connection,
    project_id: str,
    decision_id: int,
    *,
    include_revision: bool = False,
    archived: bool = False,
) -> dict[str, int | str] | None:
    revision_expression = "1"
    if include_revision and connection.execute(
        "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'decision_revisions'"
    ).fetchone() is not None:
        revision_expression = _CURRENT_REVISION

    query = f"""
        SELECT d.id, d.project_id, d.title, d.body, {revision_expression}
        FROM decisions AS d
        WHERE d.project_id = ? AND d.id = ? AND {_archive_expression(connection)} = ?
    """
    row = connection.execute(query, (project_id, decision_id, archived)).fetchone()

    if row is None:
        return None

    record_id, record_project_id, title, body, revision = row
    result = {
        "id": record_id,
        "project_id": record_project_id,
        "title": title,
        "body": body,
    }
    if include_revision:
        result["revision"] = revision
    return result


def _archive_expression(connection: sqlite3.Connection) -> str:
    archive_table = connection.execute(
        "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'decision_archives'"
    ).fetchone()
    return _HAS_ARCHIVE if archive_table else "0"


def list_search_documents(
    connection: sqlite3.Connection, project_id: str, *, archived: bool
) -> list[SearchDocument]:
    """Read current decision text for a single project and archive state."""
    return connection.execute(
        f"""
        SELECT d.id, d.title, d.body FROM decisions AS d
        WHERE d.project_id = ? AND {_archive_expression(connection)} = ?
        ORDER BY d.id
        """,
        (project_id, archived),
    ).fetchall()


def decision_search_match(
    connection: sqlite3.Connection, project_id: str, decision: dict[str, int | str], *, archived: bool = False
) -> SearchMatch:
    decision_id = int(decision["id"])
    return (
        decision,
        get_decision_evidence(connection, project_id, decision_id),
        [] if archived else get_conflict_peers(connection, project_id, decision_id),
    )

def update_decision(
    connection: sqlite3.Connection,
    *,
    project_id: str,
    decision_id: int,
    title: str,
    body: str,
    evidence: DecisionEvidence | None = None,
    expected_revision: int | None = None,
    decision_key: str | None = None,
    decision_value: str | None = None,
) -> None:
    _validate_decision_input(project_id, title, body, evidence)
    if expected_revision is not None and not 1 <= expected_revision <= 2**63 - 1:
        raise ValueError("Expected revision must be a positive SQLite integer.")

    if decision_key is not None:
        reject_secrets(decision_key)
        decision_key = normalize_key(decision_key)
    if decision_value is not None:
        decision_value = normalize_value(decision_value)

    # Hold the writer lock from the comparison through the snapshot and update.
    if expected_revision is not None and not connection.in_transaction:
        connection.execute("BEGIN IMMEDIATE")
    with connection:
        if expected_revision is not None:
            current = get_decision(connection, project_id, decision_id, include_revision=True)
            if current is None:
                raise LookupError("Decision not found.")
            if current["revision"] != expected_revision:
                raise RevisionConflictError(
                    f"Decision revision changed (expected {expected_revision}, "
                    f"current {current['revision']}). Read the decision again before updating."
                )

        snapshot = connection.execute(
            f"""
            INSERT INTO decision_revisions (
                project_id, decision_id, revision_number, title, body
            )
            SELECT
                d.project_id,
                d.id,
                {_CURRENT_REVISION},
                d.title,
                d.body
            FROM decisions AS d
            WHERE d.project_id = ? AND d.id = ?
              AND NOT EXISTS (
                  SELECT 1
                  FROM decision_archives AS a
                  WHERE a.project_id = d.project_id AND a.decision_id = d.id
              )
            """,
            (project_id, decision_id),
        )

        if snapshot.rowcount == 0:
            raise LookupError("Decision not found.")

        prior_evidence = get_decision_evidence(connection, project_id, decision_id)
        prior_position = get_position(connection, project_id, decision_id)
        if prior_position is not None and decision_key not in (None, prior_position.key):
            raise ValueError("The decision key cannot be changed within the same decision.")
        key = prior_position.key if prior_position else decision_key
        if (decision_key is not None or decision_value is not None) and (
            key is None or (decision_value is None and prior_position is None)
        ):
            raise ValueError("A new decision position requires both a key and a value.")

        if prior_evidence is not None or prior_position is not None:
            revision_number = connection.execute(
                """
                SELECT MAX(revision_number) FROM decision_revisions
                WHERE project_id = ? AND decision_id = ?
                """,
                (project_id, decision_id),
            ).fetchone()[0]
            if prior_evidence is not None:
                _write_decision_evidence(
                    connection, project_id, decision_id, prior_evidence, revision_number=revision_number
                )
            if prior_position is not None:
                write_position(connection, project_id, decision_id, prior_position, revision=revision_number)
        if key is not None and decision_value is not None:
            write_position(connection, project_id, decision_id, DecisionPosition(key, decision_value))
        if evidence is not None:
            _write_decision_evidence(connection, project_id, decision_id, evidence)

        connection.execute(
            """
            UPDATE decisions
            SET title = ?, body = ?
            WHERE project_id = ? AND id = ?
            """,
            (title, body, project_id, decision_id),
        )
        touch_decision(connection, project_id, decision_id)

def list_decision_revisions(
    connection: sqlite3.Connection,
    project_id: str,
    decision_id: int,
) -> list[dict[str, int | str]] | None:
    rows = connection.execute(
        """
        SELECT r.revision_number, r.title, r.body
        FROM decisions AS d
        LEFT JOIN decision_revisions AS r
            ON r.project_id = d.project_id AND r.decision_id = d.id
        WHERE d.project_id = ? AND d.id = ?
        ORDER BY r.revision_number
        """,
        (project_id, decision_id),
    ).fetchall()

    if not rows:
        return None

    return [
        {"revision_number": number, "title": title, "body": body}
        for number, title, body in rows
        if number is not None
    ]

def archive_decision(
    connection: sqlite3.Connection,
    *,
    project_id: str,
    decision_id: int,
) -> None:
    with connection:
        cursor = connection.execute(
            """
            INSERT INTO decision_archives (project_id, decision_id)
            SELECT project_id, id
            FROM decisions
            WHERE project_id = ? AND id = ?
            ON CONFLICT (project_id, decision_id) DO NOTHING
            """,
            (project_id, decision_id),
        )

        if cursor.rowcount == 0:
            existing_archive = connection.execute(
                """
                SELECT 1
                FROM decision_archives
                WHERE project_id = ? AND decision_id = ?
                """,
                (project_id, decision_id),
            ).fetchone()

            if existing_archive is None:
                raise LookupError("Decision not found.")


def unarchive_decision(
    connection: sqlite3.Connection,
    *,
    project_id: str,
    decision_id: int,
) -> bool:
    """Make a scoped decision active and report whether its archive marker changed."""
    scope = (project_id, decision_id)
    with connection:
        removed = connection.execute(
            "DELETE FROM decision_archives WHERE project_id = ? AND decision_id = ?", scope
        )
        if removed.rowcount:
            touch_decision(connection, project_id, decision_id)
            return True
        if connection.execute(
            "SELECT 1 FROM decisions WHERE project_id = ? AND id = ?", scope
        ).fetchone() is None:
            raise LookupError("Decision not found.")
        return False


def purge_decision(
    connection: sqlite3.Connection,
    *,
    project_id: str,
    decision_id: int,
) -> None:
    """Permanently remove a decision and its dependent rows in one transaction."""
    scope = (project_id, decision_id)
    with connection:
        reserved = connection.execute(
            """
            INSERT INTO decision_id_floor (singleton, last_purged_id)
            SELECT 1, id FROM decisions
            WHERE project_id = ? AND id = ?
            ON CONFLICT(singleton) DO UPDATE
            SET last_purged_id = MAX(decision_id_floor.last_purged_id, excluded.last_purged_id)
            """,
            scope,
        )
        if reserved.rowcount == 0:
            raise LookupError("Decision not found.")

        connection.execute(
            "DELETE FROM decision_evidence WHERE project_id = ? AND decision_id = ?", scope
        )
        connection.execute(
            "DELETE FROM decision_revisions WHERE project_id = ? AND decision_id = ?", scope
        )
        connection.execute(
            "DELETE FROM decision_archives WHERE project_id = ? AND decision_id = ?", scope
        )
        connection.execute(
            "DELETE FROM decision_positions WHERE project_id = ? AND decision_id = ?", scope
        )
        connection.execute("DELETE FROM decisions WHERE project_id = ? AND id = ?", scope)


def get_conflict_peers(
    connection: sqlite3.Connection, project_id: str, decision_id: int
) -> ConflictPeers:
    position = get_position(connection, project_id, decision_id)
    if position is None:
        return []
    return [
        (peer_id, get_decision_evidence(connection, project_id, peer_id))
        for peer_id, peer in active_positions(connection, project_id, position.key)
        if peer_id != decision_id and peer.value != position.value
    ]


def search_decisions(
    connection: sqlite3.Connection,
    *,
    project_id: str,
    query: str,
    limit: int = 10,
    archived: bool = False,
    strict_query: bool = True,
    explanations: dict[int, dict[str, object]] | None = None,
) -> list[dict[str, int | str]]:
    """Find active or archived decisions that contain all the supplied words."""
    if len(query) > 512:
        raise ValueError("Search query must be at most 512 characters.")
    terms = re.findall(r"[^\W_]+", query)
    if not 1 <= limit <= 100:
        raise ValueError("Search limit must be between 1 and 100.")
    if strict_query:
        if not terms:
            raise ValueError("Search query must contain at least one letter or digit.")
        if len(terms) > 32:
            raise ValueError("Search query must contain at most 32 words.")
    elif not terms:
        return []

    match_query = " AND ".join(f'"{term}"' for term in terms[:32])
    rows = connection.execute(
        """
        SELECT d.id, d.project_id, d.title, d.body, bm25(decision_search)
        FROM decision_search
        JOIN decisions AS d ON d.id = decision_search.rowid
        WHERE decision_search MATCH ?
          AND d.project_id = ?
          AND EXISTS (
              SELECT 1
              FROM decision_archives AS a
              WHERE a.project_id = d.project_id AND a.decision_id = d.id
          ) = ?
        ORDER BY bm25(decision_search), d.id
        LIMIT ?
        """,
        (match_query, project_id, archived, limit + 3 if strict_query and not archived else limit),
    ).fetchall()

    fts_ranks = (
        {decision_id: rank for rank, (decision_id, _, _, _, _) in enumerate(rows, start=1)}
        if explanations is not None
        else {}
    )
    scores = None
    counts = None
    if strict_query and not archived and rows:
        if explanations is not None:
            scores, counts = priority_signals(connection, project_id)
        else:
            scores = priorities(connection, project_id)
        rows = prioritize(rows, scores, lambda row: row[0])[:limit]
    if explanations is not None:
        for final_rank, (decision_id, _, _, _, bm25_score) in enumerate(rows, start=1):
            bm25_value = round(float(bm25_score), 6) + 0.0
            if strict_query:
                score = scores[decision_id] if scores is not None else 0
                count = counts[decision_id] if counts is not None else 0
                explanations[decision_id] = {
                    "rank": final_rank,
                    "fts5_rank": fts_ranks[decision_id],
                    "fts5_bm25": bm25_value,
                    "checkpoint_boost": round(priority_boost(score), 4) + 0.0,
                    "checkpoint_score": score,
                    "checkpoint_count": count,
                }
            else:
                explanations[decision_id] = {
                    "fts5_rank": fts_ranks[decision_id],
                    "fts5_bm25": bm25_value,
                }
    return [
        {"id": decision_id, "project_id": project, "title": title, "body": body}
        for decision_id, project, title, body, _ in rows
    ]


def _decode_evidence(commit: str, sources: str) -> DecisionEvidence:
    return DecisionEvidence(commit, tuple((path, digest) for path, digest in json.loads(sources)))


def list_document_evidence(
    connection: sqlite3.Connection, project_id: str, documents: list[SearchDocument],
) -> dict[int, DecisionEvidence]:
    """Read current project evidence in one batch, decoding only the selected documents."""
    if not documents or connection.execute(
        "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'decision_evidence'"
    ).fetchone() is None:
        return {}
    ids = {decision_id for decision_id, _, _ in documents}
    rows = connection.execute(
        """
        SELECT decision_id, git_commit, sources FROM decision_evidence
        WHERE project_id = ? AND revision_number = 0
        """,
        (project_id,),
    )
    return {did: _decode_evidence(commit, sources) for did, commit, sources in rows if did in ids}


def get_decision_evidence(
    connection: sqlite3.Connection,
    project_id: str,
    decision_id: int,
    *,
    revision_number: int = 0,
) -> DecisionEvidence | None:
    if connection.execute(
        "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'decision_evidence'"
    ).fetchone() is None:
        return None

    row = connection.execute(
        """
        SELECT git_commit, sources FROM decision_evidence
        WHERE project_id = ? AND decision_id = ? AND revision_number = ?
        """,
        (project_id, decision_id, revision_number),
    ).fetchone()
    if row is None:
        return None
    return _decode_evidence(*row)


def _write_decision_evidence(
    connection: sqlite3.Connection,
    project_id: str,
    decision_id: int,
    evidence: DecisionEvidence,
    *,
    revision_number: int = 0,
) -> None:
    connection.execute(
        """
        INSERT INTO decision_evidence (project_id, decision_id, revision_number, git_commit, sources)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT (project_id, decision_id, revision_number)
        DO UPDATE SET git_commit = excluded.git_commit, sources = excluded.sources
        """,
        (project_id, decision_id, revision_number, evidence.commit, json.dumps(evidence.files)),
    )
