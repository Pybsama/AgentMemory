import json
import sqlite3
from collections import Counter
from contextlib import closing
from itertools import groupby

import typer

from ..conflicts import active_positions, normalize_key
from ..project import default_database_path
from ..embedding_model import SemanticSearchError, download_model
from ..semantic import semantic_search, uses_identifier_anchor
from ..storage import SearchMatch, decision_search_match, get_decision_evidence, initialize_storage, search_decisions
from .context import (
    DatabaseOption,
    DecisionKeyOption,
    ProjectOption,
    _existing_project_id,
    _project_scope,
    _read_checkout,
    _review,
    decision_review,
    decision_review_details,
)


def _search_with_evidence(
    connection: sqlite3.Connection,
    project_id: str,
    query: str,
    limit: int,
    *,
    archived: bool,
    explanations: dict[int, dict[str, object]] | None = None,
) -> list[SearchMatch]:
    return [
        decision_search_match(connection, project_id, decision, archived=archived)
        for decision in search_decisions(
            connection,
            project_id=project_id,
            query=query,
            limit=limit,
            archived=archived,
            explanations=explanations,
        )
    ]


def _explain_entry(
    decision_id: int,
    explanations: dict[int, dict[str, object]],
    *,
    withheld: bool,
    active_filters: list[str],
    evidence_count: int,
    conflict_detected: bool,
) -> dict[str, object]:
    signal = dict(explanations.get(decision_id, {}))
    signal["review_gate"] = "withheld" if withheld else "passed"
    signal["active_filters"] = active_filters
    signal["evidence_review_count"] = evidence_count
    signal["conflict_detected"] = conflict_detected
    return signal


def _format_explain_line(signal: dict[str, object]) -> str:
    parts = [f"rank={signal.get('rank')}"]
    if "fts5_rank" in signal:
        parts.append(f"fts5_rank={signal['fts5_rank']}")
        if signal.get("fts5_bm25") is not None:
            parts.append(f"fts5_bm25={signal['fts5_bm25']}")
    if "semantic_score" in signal:
        parts.append(f"semantic_rank={signal.get('semantic_rank')}")
        parts.append(f"semantic_score={signal['semantic_score']}")
    rrf = signal.get("rrf")
    if isinstance(rrf, dict):
        parts.append(
            f"rrf={rrf['score']} (lex={rrf['lexical_score']}, sem={rrf['semantic_score']}, k={rrf['k']})"
        )
    parts.append(
        f"checkpoint_boost={signal.get('checkpoint_boost')} "
        f"(score={signal.get('checkpoint_score')}, checkpoints={signal.get('checkpoint_count')})"
    )
    parts.append(f"review_gate={signal['review_gate']}")
    active_filters = signal.get("active_filters")
    if isinstance(active_filters, list) and active_filters:
        parts.append(f"filters={','.join(str(item) for item in active_filters)}")
    return " ".join(parts)


def conflicts(
    db: DatabaseOption = None,
    project: ProjectOption = None,
    key: DecisionKeyOption = None,
) -> None:
    """List conflicting decision values for the current checkout."""
    scope = _project_scope(project)
    db_uri = f"{(db or default_database_path()).resolve().as_uri()}?mode=ro"
    try:
        key = normalize_key(key) if key is not None else None
        with closing(sqlite3.connect(db_uri, uri=True)) as connection:
            connection.execute("BEGIN")
            project_id = _existing_project_id(connection, scope)
            entries = [
                (decision_id, position, get_decision_evidence(connection, project_id, decision_id))
                for decision_id, position in active_positions(connection, project_id, key)
            ]
    except LookupError:
        entries = []
    except ValueError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=2) from error
    except sqlite3.Error as error:
        typer.echo("Could not read decision conflicts.", err=True)
        raise typer.Exit(code=1) from error

    checkout = _read_checkout() if any(evidence is not None for _, _, evidence in entries) else None
    found = False
    for topic, group in groupby(entries, key=lambda entry: entry[1].key):
        eligible = [
            (decision_id, position.value)
            for decision_id, position, evidence in group
            if evidence is None or not _review(checkout, evidence)
        ]
        if len({value for _, value in eligible}) < 2:
            continue
        found = True
        typer.echo(f"Conflicting values for {topic}")
        for decision_id, value in eligible:
            typer.echo(f"  Decision {decision_id}: {value!r}")
    if not found:
        typer.echo("No conflicting decisions.")


def semantic_setup() -> None:
    """Download and verify the optional offline search model."""
    try:
        directory = download_model()
    except SemanticSearchError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from error
    typer.echo(f"Semantic model ready at {directory}")


def search(
    db: DatabaseOption = None,
    project: ProjectOption = None,
    query: str = typer.Option(..., "--query", help="Words to search for."),
    limit: int = typer.Option(10, "--limit", min=1, max=100, help="Maximum results."),
    archived: bool = typer.Option(False, "--archived", help="Search only archived decisions."),
    semantic: bool = typer.Option(False, "--semantic", help="Rank by meaning using the offline CPU model."),
    hybrid: bool = typer.Option(False, "--hybrid", help="Combine FTS5 and offline semantic rankings."),
    explain: bool = typer.Option(False, "--explain", help="Include deterministic ranking and review-gate factors."),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON output."),
) -> None:
    """Search decisions in a project."""
    if semantic and hybrid:
        typer.echo("Choose either --semantic or --hybrid.", err=True)
        raise typer.Exit(code=2)
    scope = _project_scope(project)
    database = (db or default_database_path()).resolve()
    db_uri = database.as_uri()
    explanations: dict[int, dict[str, object]] | None = {} if explain else None

    try:
        with closing(sqlite3.connect(f"{db_uri}?mode=ro", uri=True)) as connection:
            connection.execute("BEGIN")
            project_id = _existing_project_id(connection, scope)
            needs_index = not semantic and connection.execute("PRAGMA user_version").fetchone()[0] < 1
            if not (needs_index or semantic or hybrid):
                decisions = _search_with_evidence(
                    connection, project_id, query, limit, archived=archived, explanations=explanations
                )

        if needs_index:
            with closing(sqlite3.connect(f"{db_uri}?mode=rw", uri=True)) as connection:
                initialize_storage(connection)
                if not hybrid:
                    connection.execute("BEGIN")
                    decisions = _search_with_evidence(
                        connection, project_id, query, limit, archived=archived, explanations=explanations
                    )
        if semantic or hybrid:
            decisions = semantic_search(
                database, project_id, query, limit, archived=archived, hybrid=hybrid,
                explanations=explanations,
            )
    except LookupError:
        decisions = []
    except ValueError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=2) from error
    except SemanticSearchError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from error
    except (OSError, sqlite3.Error) as error:
        typer.echo("Could not search the memory database.", err=True)
        raise typer.Exit(code=1) from error

    mode = "hybrid" if hybrid else ("semantic" if semantic else "lexical")

    if not explain and not as_json:
        if not decisions:
            typer.echo("No matching decisions.")
            return

        checkout = _read_checkout() if any(evidence is not None or peers for _, evidence, peers in decisions) else None
        for decision, evidence, peers in decisions:
            reasons = decision_review(checkout, evidence, peers)
            if reasons:
                typer.echo(f"{decision['id']}: Needs review. {' '.join(reasons)}")
                continue
            typer.echo(f"{decision['id']}: {decision['title']}")
            typer.echo(decision["body"])
        return

    checkout = _read_checkout() if any(evidence is not None or peers for _, evidence, peers in decisions) else None
    if as_json:
        results: list[dict[str, object]] = []
        withheld_counts: Counter[str] = Counter()
        for decision, evidence, peers in decisions:
            decision_id = int(decision["id"])
            reasons, evidence_count, conflict_detected = decision_review_details(checkout, evidence, peers)
            active_filters: list[str] = []
            if evidence_count:
                active_filters.append("evidence_review")
                withheld_counts["evidence_review"] += 1
            elif conflict_detected:
                active_filters.append("conflict")
                withheld_counts["conflict"] += 1
            if reasons:
                entry: dict[str, object] = {
                    "decision_id": decision_id,
                    "status": "needs_review",
                    "withheld": True,
                }
            else:
                entry = {
                    "decision_id": decision_id,
                    "status": "available",
                    "title": str(decision["title"]),
                    "body": str(decision["body"]),
                }
            if explain and explanations is not None:
                entry["explain"] = _explain_entry(
                    decision_id,
                    explanations,
                    withheld=bool(reasons),
                    active_filters=active_filters,
                    evidence_count=evidence_count,
                    conflict_detected=conflict_detected,
                )
            results.append(entry)

        payload: dict[str, object] = {"mode": mode}
        if explain:
            filters: dict[str, object] = {
                "archived": archived,
                "checkpoint_priority": not archived,
                "evidence_review": True,
                "conflict_review": not archived,
            }
            if semantic or hybrid:
                filters["identifier_anchor"] = uses_identifier_anchor(query)
            payload["filters"] = filters
            payload["summary"] = {
                "returned": len(results),
                "available": len(results) - sum(withheld_counts.values()),
                "withheld_by_reason": dict(sorted(withheld_counts.items())),
            }
        payload["results"] = results
        typer.echo(json.dumps(payload))
        return

    if not decisions:
        typer.echo("No matching decisions.")
        typer.echo(f"Explain: mode={mode} archived={'true' if archived else 'false'} returned=0")
        return

    assert explanations is not None
    for decision, evidence, peers in decisions:
        decision_id = int(decision["id"])
        reasons, evidence_count, conflict_detected = decision_review_details(checkout, evidence, peers)
        active_filters = []
        if evidence_count:
            active_filters.append("evidence_review")
        elif conflict_detected:
            active_filters.append("conflict")
        signal = _explain_entry(
            decision_id,
            explanations,
            withheld=bool(reasons),
            active_filters=active_filters,
            evidence_count=evidence_count,
            conflict_detected=conflict_detected,
        )
        if reasons:
            typer.echo(f"{decision_id}: Needs review.")
        else:
            typer.echo(f"{decision_id}: {decision['title']}")
            typer.echo(decision["body"])
        typer.echo(f"  explain: {_format_explain_line(signal)}")
