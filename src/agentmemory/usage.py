"""Content-free daily counters for local MCP response reports."""

import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .preferences import preferences, scope_key
from .project import GitProject, default_database_path


RETENTION_DAYS = 90
TOOLS = {
    "git_overview", "git_findings", "git_explain", "git_preflight", "git_diff_preflight",
    "git_onboarding", "git_architecture", "git_architecture_diff", "git_dependency_history",
    "git_decisions",
    "memory_store", "memory_get", "memory_search", "session_checkpoint",
    "session_resume", "error_store", "error_search",
}


def usage_path() -> Path:
    return default_database_path().parent / "reports" / "usage.sqlite3"


def record_call(scope: str, tool: str, sent: int, baseline: int | None) -> None:
    """Keep reporting failures independent of the caller's completed memory operation."""
    if tool not in TOOLS or os.environ.get("AGENTMEMORY_USAGE") == "0":
        return
    today = datetime.now(UTC).date()
    cutoff = today - timedelta(days=RETENTION_DAYS - 1)
    before = sent if baseline is None else baseline
    try:
        if not preferences(scope).usage:
            return
        path = usage_path()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not path.exists():
            path.touch(mode=0o600, exist_ok=True)
        # Reserve the writer before schema checks so concurrent calls queue at
        # one bounded lock acquisition, including on first use.
        with closing(sqlite3.connect(path, timeout=1.0)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("""
                CREATE TABLE IF NOT EXISTS daily_usage (
                    scope TEXT NOT NULL, day TEXT NOT NULL, tool TEXT NOT NULL,
                    calls INTEGER NOT NULL, reduced INTEGER NOT NULL,
                    before_bytes INTEGER NOT NULL, sent_bytes INTEGER NOT NULL,
                    PRIMARY KEY(scope, day, tool)
                ) WITHOUT ROWID
            """)
            connection.execute("CREATE INDEX IF NOT EXISTS usage_day ON daily_usage(day)")
            connection.execute("DELETE FROM daily_usage WHERE day < ?", (cutoff.isoformat(),))
            connection.execute("""
                INSERT INTO daily_usage VALUES (?, ?, ?, 1, ?, ?, ?)
                ON CONFLICT(scope, day, tool) DO UPDATE SET
                    calls = calls + 1,
                    reduced = reduced + excluded.reduced,
                    before_bytes = before_bytes + excluded.before_bytes,
                    sent_bytes = sent_bytes + excluded.sent_bytes
            """, (scope, today.isoformat(), tool, int(before > sent), before, sent))
    except (OSError, sqlite3.Error, ValueError):
        return


def usage_report(database: Path, project: GitProject | str) -> dict:
    today = datetime.now(UTC).date()
    cutoff = today - timedelta(days=RETENTION_DAYS - 1)
    result = {"today": today.isoformat(), "days": RETENTION_DAYS, "git": isinstance(project, GitProject), "rows": []}
    path = usage_path()
    if not path.is_file() or isinstance(project, str):
        return result
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as connection:
        if not connection.execute("SELECT 1 FROM sqlite_schema WHERE name = 'daily_usage'").fetchone():
            return result
        connection.row_factory = sqlite3.Row
        rows = connection.execute("""
            SELECT day, tool, calls, reduced, before_bytes, sent_bytes FROM daily_usage
            WHERE scope = ? AND day BETWEEN ? AND ? ORDER BY day DESC, tool
        """, (scope_key(database, project), cutoff.isoformat(), today.isoformat()))
        result["rows"] = [dict(row) for row in rows]
    return result
