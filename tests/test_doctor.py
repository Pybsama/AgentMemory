import json
import shutil
import sqlite3
from contextlib import closing

import pytest
from typer.testing import CliRunner

from agentmemory import diagnostics
from agentmemory._cli import doctor
from agentmemory._mcp.stdio_probe import probe_legacy_stdio
from agentmemory.cli import app
from agentmemory.embedding_model import SemanticSearchError
from agentmemory.project import run_git
from agentmemory.storage import initialize_storage


def test_doctor_json_warnings_and_default_text(tmp_path, monkeypatch):
    checks = [
        diagnostics.Check("PASS", "SQLite FTS5", "Query passed."),
        diagnostics.Check("WARN", "Git", "Check failed for https://user:private@example.invalid"),
    ]
    monkeypatch.setattr(doctor, "installation_checks", lambda *args, **kwargs: checks)
    runner = CliRunner()
    args = ["doctor", "--db", str(tmp_path / "new.sqlite3")]

    plain = runner.invoke(app, args)
    assert plain.exit_code == 0
    assert plain.stdout == "".join(f"[{c.status}] {c.name} - {c.detail}\n" for c in checks)

    result = runner.invoke(app, [*args, "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["ok"] is True
    assert [(c["status"], c["name"]) for c in data["checks"]] == [("PASS", "SQLite FTS5"), ("WARN", "Git")]
    assert all(set(c) == {"name", "status", "detail"} and c["detail"] for c in data["checks"])
    assert "private" not in result.stdout


def test_doctor_json_failure_hides_model_errors_and_does_not_create_database(tmp_path, monkeypatch):
    def unavailable(directory):
        raise SemanticSearchError("private-model-detail")

    monkeypatch.setattr(diagnostics, "_load_encoder", unavailable)
    monkeypatch.setenv("AGENTMEMORY_MODEL_DIR", str(tmp_path / "model"))
    database = tmp_path / "private-db.sqlite3"
    result = CliRunner().invoke(app, ["doctor", "--db", str(database), "--semantic", "--json"])

    assert result.exit_code == 1, result.output
    data = json.loads(result.stdout)
    assert data["ok"] is False
    by_name = {c["name"]: c["status"] for c in data["checks"]}
    assert by_name["Database"] == "INFO"
    assert by_name["Semantic search"] == "FAIL"
    assert "private" not in result.stdout
    assert not database.exists()


def test_doctor_json_with_corrupt_database_preserves_bytes(tmp_path):
    database = tmp_path / "private-db.sqlite3"
    before = b"Not a SQLite file" * 10
    database.write_bytes(before)
    result = CliRunner().invoke(app, ["doctor", "--json", "--db", str(database)])

    assert result.exit_code == 1
    data = json.loads(result.stdout)
    assert data["ok"] is False
    assert any(c["name"] == "Database" and c["status"] == "FAIL" for c in data["checks"])
    assert database.name not in result.stdout
    assert database.read_bytes() == before


def test_doctor_reports_first_run_without_creating_a_database(tmp_path, monkeypatch):
    database = tmp_path / "memory.sqlite3"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENTMEMORY_DB", str(database))
    runner = CliRunner()

    result = runner.invoke(app, ["doctor"])

    assert result.exit_code == 0, result.output
    assert "[PASS] SQLite FTS5" in result.output
    assert "[INFO] Database" in result.output
    assert str(database) in result.output
    assert not database.exists()


@pytest.mark.parametrize("schema", ["current", "legacy", "unrelated", "corrupt"])
def test_doctor_checks_database_health_without_modifying_the_file(tmp_path, schema):
    database = tmp_path / "memory.sqlite3"
    if schema == "corrupt":
        database.write_bytes(b"Not a SQLite file" * 10)
    else:
        with closing(sqlite3.connect(database)) as connection:
            if schema == "current":
                initialize_storage(connection)
            elif schema == "legacy":
                connection.execute(
                    "CREATE TABLE decisions (id INTEGER PRIMARY KEY, project_id TEXT, title TEXT, body TEXT)"
                )
            else:
                connection.execute("CREATE TABLE unrelated (id INTEGER)")
    before = database.read_bytes()

    result = CliRunner().invoke(app, ["doctor", "--db", str(database)])

    expected_status = {"current": "PASS", "legacy": "WARN", "unrelated": "FAIL", "corrupt": "FAIL"}[schema]
    assert result.exit_code == int(expected_status == "FAIL"), result.output
    assert f"[{expected_status}] Database" in result.output
    assert database.read_bytes() == before


def test_doctor_optional_model_failure_does_not_download_anything(tmp_path, monkeypatch):
    def unavailable(directory):
        raise SemanticSearchError("Model files are missing. Run 'agentmemory semantic-setup'.")

    monkeypatch.setattr(diagnostics, "_load_encoder", unavailable)
    database = tmp_path / "new.sqlite3"
    model = tmp_path / "model"
    monkeypatch.setenv("AGENTMEMORY_MODEL_DIR", str(model))

    result = CliRunner().invoke(app, ["doctor", "--semantic", "--db", str(database)])

    assert result.exit_code == 1, result.output
    assert "[FAIL] Semantic search" in result.output and "semantic-setup" in result.output
    assert not model.exists()
    assert not database.exists()


@pytest.mark.skipif(shutil.which("git") is None, reason="The MCP handshake requires Git.")
def test_doctor_checks_real_mcp_handshake_without_creating_a_database(tmp_path, monkeypatch):
    run_git(tmp_path, "init", "--quiet").check_returncode()
    monkeypatch.chdir(tmp_path)
    database = tmp_path / "new.sqlite3"

    result = CliRunner().invoke(app, ["doctor", "--mcp", "--db", str(database)])

    assert result.exit_code == 0, result.output
    assert "[PASS] Git" in result.output
    assert "[PASS] MCP stdio" in result.output and "17 required tools" in result.output
    assert not database.exists()

    result = CliRunner().invoke(app, ["doctor", "--mcp", "--db", str(database), "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["ok"] is True
    assert any(c["name"] == "MCP stdio" and c["status"] == "PASS" for c in data["checks"])
    assert database.name not in result.stdout
    assert not database.exists()


@pytest.mark.skipif(shutil.which("git") is None, reason="The MCP handshake requires Git.")
def test_ordinary_subprocess_pipes_negotiate_mcp_without_creating_a_database(tmp_path):
    run_git(tmp_path, "init", "--quiet").check_returncode()
    database = tmp_path / "new.sqlite3"

    version, tools = probe_legacy_stdio(tmp_path, database)

    assert version == "2025-11-25"
    assert tools == {"memory_store", "memory_get", "memory_search", "session_checkpoint", "session_resume", "error_store", "error_search", "git_overview", "git_findings", "git_explain", "git_preflight", "git_diff_preflight", "git_onboarding", "git_architecture", "git_architecture_diff", "git_dependency_history", "git_decisions"}
    assert not database.exists()
