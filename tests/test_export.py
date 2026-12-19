import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agentmemory.cli import app
from agentmemory.evidence import DecisionEvidence
from agentmemory.storage import add_decision, archive_decision, initialize_storage


@pytest.fixture
def export_args(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    db = tmp_path / "memory.db"
    with closing(sqlite3.connect(db)) as connection, connection:
        initialize_storage(connection)
        add_decision(connection, project_id="one", title="Yerel hafıza", body="Keep $title\nlocal.")
        add_decision(connection, project_id="two", title="Private", body="Other project")
        for choice in ("red", "green"):
            add_decision(connection, project_id="one", title=choice, body="Conflict",
                         decision_key="color", decision_value=choice)
        add_decision(connection, project_id="one", title="Stale", body="Needs review",
                     evidence=DecisionEvidence("a" * 40, ()))
        archived = add_decision(connection, project_id="one", title="Old", body="Archived")
        archive_decision(connection, project_id="one", decision_id=archived)
    return ["export", "--db", str(db), "--project", "one", "--output", "report.txt"]


@pytest.mark.parametrize("mode", ["markdown", "jsonl", "plugin", "installed"])
def test_export_json_summary_preserves_output(export_args, tmp_path, monkeypatch, mode):
    from agentmemory.plugins import registry

    runner = CliRunner()
    template = str(Path(__file__).resolve().parents[1] / "examples" / "plugins" / "decision-summary.toml")
    args = []
    if mode == "installed":
        monkeypatch.setattr(registry, "registry_path", lambda: tmp_path / "plugins.db")
        scope = export_args[1:5]
        assert runner.invoke(app, ["plugin", "install", template, *scope]).exit_code == 0
        assert runner.invoke(app, ["plugin", "enable", "decision-summary", *scope]).exit_code == 0
        args = ["--installed", "decision-summary"]
    elif mode == "plugin":
        args = ["--plugin", template]
    elif mode == "jsonl":
        args = ["--format", mode]

    plain = runner.invoke(app, [*export_args[:-1], "plain.txt", *args])
    assert plain.exit_code == 0 and plain.output == "Exported 1 decisions. Skipped 3 needing review.\n"
    result = runner.invoke(app, [*export_args, *args, "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {"format": mode, "decisions": 1, "skipped_review": 3, "created": True}
    assert (tmp_path / "report.txt").read_bytes() == (tmp_path / "plain.txt").read_bytes()


@pytest.mark.parametrize("count", [100, 1000])
def test_portable_export_batches_reads(tmp_path, monkeypatch, count):
    db = tmp_path / "memory.db"
    with closing(sqlite3.connect(db)) as conn, conn:
        initialize_storage(conn)
        conn.executemany(
            "INSERT INTO decisions (project_id, title, body) VALUES ('one', ?, 'body')",
            ((str(i),) for i in range(count)),
        )

    statements = []
    connect = sqlite3.connect

    def traced_connect(*args, **kwargs):
        connection = connect(*args, **kwargs)
        connection.set_trace_callback(statements.append)
        return connection

    monkeypatch.setattr(sqlite3, "connect", traced_connect)
    result = CliRunner().invoke(app, [
        "export", "--db", str(db), "--project", "one", "--format", "portable",
        "--output", str(tmp_path / "bundle.json"), "--json",
    ])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["decisions"] == count
    assert statements[0] == "BEGIN"
    # One project batch, including schema probes, positions and errors.
    assert len(statements) <= 10


def test_portable_json_summary_matches_bundle(export_args, tmp_path):
    from agentmemory.error_memory import save_error
    from agentmemory.exporters import compute_portable_digest

    with closing(sqlite3.connect(tmp_path / "memory.db")) as conn, conn:
        save_error(conn, "one", "Private problem", "Private resolution")
        save_error(conn, "two", "Other problem", "Other resolution")
        for value in ("old", "current", "stale", "other"):
            project = "two" if value == "other" else "one"
            did = add_decision(
                conn, project_id=project, title=value, body="Choice",
                decision_key="engine", decision_value=value,
                evidence=DecisionEvidence("b" * 40, ()) if value == "stale" else None,
            )
            if value == "old":
                archive_decision(conn, project_id=project, decision_id=did)
        add_decision(conn, project_id="one", title="Also current", body="Same value",
                     decision_key="engine", decision_value="current")
    result = CliRunner().invoke(app, [*export_args, "--format", "portable", "--json"])
    assert result.exit_code == 0, result.output
    bundle = json.loads((tmp_path / "report.txt").read_bytes())
    assert bundle["records"] == {
        "decisions": [
            {"title": "Yerel hafıza", "body": "Keep $title\nlocal.", "decision_key": None, "decision_value": None},
            {"title": "current", "body": "Choice", "decision_key": "engine", "decision_value": "current"},
            {"title": "Also current", "body": "Same value", "decision_key": "engine", "decision_value": "current"},
        ],
        "errors": [{"error": "Private problem", "solution": "Private resolution"}],
    }
    assert json.loads(result.output) == {
        "format": "portable", "schema_version": 1, "decisions": 3, "errors": 1,
        "skipped_review": 4, "created": True, "digest": compute_portable_digest(bundle["records"]),
    }
    assert json.loads(result.output)["digest"] == bundle["integrity"]["digest"]


@pytest.mark.parametrize("mode", ["portable", "markdown", "jsonl"])
def test_empty_export_json_creates_no_file(export_args, tmp_path, mode):
    export_args[4] = "empty"
    result = CliRunner().invoke(app, [*export_args, "--format", mode, "--json"])
    assert result.exit_code == 0, result.output
    expected = {"format": mode, "decisions": 0, "skipped_review": 0, "created": False}
    if mode == "portable":
        expected.update(schema_version=1, errors=0, digest=None)
    assert json.loads(result.output) == expected
    assert not (tmp_path / "report.txt").exists()


def test_export_json_errors_are_safe(export_args, tmp_path):
    runner = CliRunner()
    path = tmp_path / "report.txt"
    path.write_bytes(b"existing")
    result = runner.invoke(app, [*export_args, "--json"])
    assert result.exit_code == 1 and path.read_bytes() == b"existing"
    assert json.loads(result.output) == {"error": "Output already exists. Choose a new path."}
    path.unlink()

    secret = "api_key=synthetic-test-value-42"
    with closing(sqlite3.connect(tmp_path / "memory.db")) as conn, conn:
        conn.execute("INSERT INTO decisions(project_id,title,body) VALUES ('one','Legacy',?)", (secret,))
    result = runner.invoke(app, [*export_args, "--json"])
    assert result.exit_code == 1 and not path.exists()
    assert json.loads(result.output) == {"error": "Potential secret detected. Export cancelled."}


@pytest.mark.parametrize(("change", "code"), [("conflict", 2), ("plugin", 2), ("database", 1), ("output", 1)])
def test_export_json_invalid_inputs_hide_paths(export_args, tmp_path, change, code):
    private = str(tmp_path / "private-name")
    if change == "database":
        (tmp_path / "memory.db").write_bytes(b"invalid database")
    elif change == "output":
        export_args[-1] = str(tmp_path / "private-name" / "report.txt")
    else:
        export_args.extend(["--plugin", private])
        if change == "conflict":
            export_args.extend(["--format", "jsonl"])
    result = CliRunner().invoke(app, [*export_args, "--json"])
    assert result.exit_code == code
    assert set(json.loads(result.output)) == {"error"}
    assert "private-name" not in result.output and "memory.db" not in result.output
    assert not (tmp_path / "report.txt").exists()


def test_portable_json_error_only_bundle_is_created(export_args, tmp_path):
    from agentmemory.error_memory import save_error

    with closing(sqlite3.connect(tmp_path / "memory.db")) as conn, conn:
        save_error(conn, "errors-only", "Private error", "Private fix")
    export_args[4] = "errors-only"
    result = CliRunner().invoke(app, [*export_args, "--format", "portable", "--json"])
    assert result.exit_code == 0, result.output
    bundle = json.loads((tmp_path / "report.txt").read_bytes())
    assert json.loads(result.output) == {
        "format": "portable", "schema_version": 1, "decisions": 0, "errors": 1,
        "skipped_review": 0, "created": True, "digest": bundle["integrity"]["digest"],
    }


def test_scoped_jsonl_and_existing_destination(export_args, tmp_path):
    output = tmp_path / "report.txt"
    runner = CliRunner()
    result = runner.invoke(app, [*export_args, "--format", "jsonl"])
    assert result.exit_code == 0, result.output
    assert "Skipped 3" in result.output
    original = output.read_bytes()
    assert json.loads(original) == {"id": 1, "title": "Yerel hafıza", "body": "Keep $title\nlocal."}
    assert runner.invoke(app, export_args).exit_code == 1
    assert output.read_bytes() == original


def test_markdown_and_explicit_plugin(export_args, tmp_path):
    plugin = tmp_path / "report.toml"
    plugin.write_text('version = 1\ntemplate = "$id / $title / $body"', encoding="utf-8")
    runner = CliRunner()
    result = runner.invoke(app, export_args)
    assert result.exit_code == 0, result.output
    assert (tmp_path / "report.txt").read_text(encoding="utf-8").startswith("## Decision 1 — Yerel hafıza")
    result = runner.invoke(app, [*export_args[:-1], "custom.txt", "--plugin", str(plugin)])
    assert result.exit_code == 0, result.output
    assert (tmp_path / "custom.txt").read_bytes().decode() == "1 / Yerel hafıza / Keep $title\nlocal.\n"


@pytest.mark.parametrize("spec", [
    'version = 2\ntemplate = "$title"',
    'version = 1\ntemplate = "$environment"',
    'version = 1\ntemplate = "$body"\ncommand = "unexpected"',
    'version = 1\ntemplate = "$"',
    "broken",
])
def test_invalid_plugins_fail_before_writing(export_args, tmp_path, spec):
    plugin = tmp_path / "bad.toml"
    plugin.write_text(spec, encoding="utf-8")
    result = CliRunner().invoke(app, [*export_args, "--plugin", str(plugin)])
    assert result.exit_code == 2
    assert not (tmp_path / "report.txt").exists()


def test_secret_in_legacy_record_cancels_whole_export(export_args, tmp_path):
    secret = "api_key=synthetic-test-value-42"
    with closing(sqlite3.connect(tmp_path / "memory.db")) as connection, connection:
        connection.execute("INSERT INTO decisions(project_id,title,body) VALUES ('one','Legacy',?)", (secret,))
    result = CliRunner().invoke(app, export_args)
    assert result.exit_code == 1 and secret not in result.output
    assert not (tmp_path / "report.txt").exists()
    assert not list(tmp_path.glob(".agentmemory-*"))


def test_portable_export_import_roundtrip_duplicates_conflicts_and_dry_run(tmp_path, monkeypatch):
    from agentmemory.error_memory import save_error, search_errors
    from agentmemory.exporters import compute_portable_digest
    from agentmemory.importers import ImportValidationError, import_portable_bundle, load_portable_bundle
    from agentmemory.storage import list_search_documents

    monkeypatch.chdir(tmp_path)
    src_db = tmp_path / "source.db"
    with closing(sqlite3.connect(src_db)) as conn, conn:
        initialize_storage(conn)
        add_decision(
            conn,
            project_id="alpha",
            title="Storage engine",
            body="Use local SQLite with WAL mode.",
            decision_key="storage",
            decision_value="sqlite",
        )
        add_decision(conn, project_id="other", title="Other project", body="Must not leak.")
        save_error(conn, "alpha", "SQLite locked on Windows", "Close handles with contextlib.closing.")

    bundle_path = tmp_path / "portable.json"
    runner = CliRunner()
    exp = runner.invoke(
        app,
        ["export", "--format", "portable", "--db", str(src_db), "--project", "alpha", "--output", str(bundle_path)],
    )
    assert exp.exit_code == 0, exp.output
    raw_bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    assert raw_bundle["format"] == "agentmemory-portable"
    assert raw_bundle["schema_version"] == 1
    assert raw_bundle["integrity"]["algorithm"] == "sha256"
    assert len(raw_bundle["records"]["decisions"]) == 1
    assert len(raw_bundle["records"]["errors"]) == 1
    assert "Other project" not in bundle_path.read_text(encoding="utf-8")
    assert str(tmp_path) not in bundle_path.read_text(encoding="utf-8")

    # 1. Dry-run on non-existent target DB must not create DB file.
    dst_db = tmp_path / "dest.db"
    dry = runner.invoke(
        app,
        ["import", str(bundle_path), "--dry-run", "--json", "--db", str(dst_db), "--project", "beta"],
    )
    assert dry.exit_code == 0, dry.output
    dry_data = json.loads(dry.output)
    assert dry_data["dry_run"] is True
    assert dry_data["applied"] is False
    assert dry_data["new_decisions"] == 1
    assert dry_data["new_errors"] == 1
    assert not dst_db.exists()

    # 2. Live import requires --yes in --json mode.
    missing_yes = runner.invoke(
        app,
        ["import", str(bundle_path), "--json", "--db", str(dst_db), "--project", "beta"],
    )
    assert missing_yes.exit_code == 2
    assert not dst_db.exists()

    # 3. Live import applies decisions + errors strictly into project "beta".
    imp = runner.invoke(
        app,
        ["import", str(bundle_path), "--yes", "--json", "--db", str(dst_db), "--project", "beta"],
    )
    assert imp.exit_code == 0, imp.output
    imp_data = json.loads(imp.output)
    assert imp_data["applied"] is True
    assert imp_data["imported_decisions"] == 1
    assert imp_data["imported_errors"] == 1
    with closing(sqlite3.connect(dst_db)) as conn:
        assert len(list_search_documents(conn, "beta", archived=False)) == 1
        assert len(list_search_documents(conn, "alpha", archived=False)) == 0
        assert len(search_errors(conn, "beta")) == 1

    # 4. Re-importing skips exact duplicates cleanly.
    dup = runner.invoke(
        app,
        ["import", str(bundle_path), "--yes", "--json", "--db", str(dst_db), "--project", "beta"],
    )
    assert dup.exit_code == 0, dup.output
    dup_data = json.loads(dup.output)
    assert dup_data["imported_decisions"] == 0
    assert dup_data["imported_errors"] == 0
    assert dup_data["skipped_duplicate_decisions"] == 1
    assert dup_data["skipped_duplicate_errors"] == 1

    # 5. Conflicting decision key/value & error solution are reported and never silently overwritten.
    conflict_records = {
        "decisions": [
            {
                "title": "Switch storage",
                "body": "Use Postgres instead.",
                "decision_key": "storage",
                "decision_value": "postgres",
            }
        ],
        "errors": [
            {
                "error": "SQLite locked on Windows",
                "solution": "Different conflicting solution.",
            }
        ],
    }
    conflict_file = tmp_path / "conflicts.json"
    conflict_file.write_text(
        json.dumps(
            {
                "format": "agentmemory-portable",
                "schema_version": 1,
                "exported_at": "2026-12-18T00:00:00Z",
                "records": conflict_records,
                "integrity": {"algorithm": "sha256", "digest": compute_portable_digest(conflict_records)},
            }
        ),
        encoding="utf-8",
    )
    conf_res = runner.invoke(
        app,
        ["import", str(conflict_file), "--yes", "--json", "--db", str(dst_db), "--project", "beta"],
    )
    assert conf_res.exit_code == 0, conf_res.output
    conf_data = json.loads(conf_res.output)
    assert conf_data["imported_decisions"] == 0
    assert conf_data["imported_errors"] == 0
    assert conf_data["conflict_count"] == 2
    assert {c["reason"] for c in conf_data["conflicts"]} == {
        "decision_key_conflict",
        "error_solution_conflict",
    }

    # 6. Validation failures: tampered digest, bad schema version, unknown path field, embedded secret.
    tampered = tmp_path / "tampered.json"
    bad_payload = json.loads(bundle_path.read_text(encoding="utf-8"))
    bad_payload["records"]["decisions"][0]["title"] = "Tampered title"
    tampered.write_text(json.dumps(bad_payload), encoding="utf-8")
    with pytest.raises(ImportValidationError, match="checksum"):
        load_portable_bundle(tampered)

    bad_ver = tmp_path / "bad_ver.json"
    bad_ver_payload = json.loads(bundle_path.read_text(encoding="utf-8"))
    bad_ver_payload["schema_version"] = 99
    bad_ver.write_text(json.dumps(bad_ver_payload), encoding="utf-8")
    with pytest.raises(ImportValidationError, match="schema_version"):
        load_portable_bundle(bad_ver)

    bad_secret_records = {
        "decisions": [{"title": "Leak", "body": "api_key=synthetic-test-value-42", "decision_key": None, "decision_value": None}],
        "errors": [],
    }
    secret_file = tmp_path / "secret.json"
    secret_file.write_text(
        json.dumps(
            {
                "format": "agentmemory-portable",
                "schema_version": 1,
                "exported_at": "2026-12-18T00:00:00Z",
                "records": bad_secret_records,
                "integrity": {"algorithm": "sha256", "digest": compute_portable_digest(bad_secret_records)},
            }
        ),
        encoding="utf-8",
    )
    assert runner.invoke(app, ["import", str(secret_file), "--dry-run", "--db", str(dst_db), "--project", "beta"]).exit_code == 1

    # 7. Mid-transaction error rolls back completely (zero partial writes).
    rollback_db = tmp_path / "rollback.db"
    parsed = load_portable_bundle(bundle_path)

    def _boom(_conn):
        raise RuntimeError("Simulated mid-import failure")

    with pytest.raises(RuntimeError, match="Simulated"):
        import_portable_bundle(rollback_db, "gamma", parsed, dry_run=False, _on_before_commit=_boom)
    with closing(sqlite3.connect(rollback_db)) as conn:
        assert list_search_documents(conn, "gamma", archived=False) == []
        assert search_errors(conn, "gamma") == []


def test_portable_import_preserves_independent_git_clone_isolation(tmp_path, monkeypatch):
    import subprocess

    from agentmemory.database.store import find_git_project_id
    from agentmemory.project import resolve_git_project
    from agentmemory.storage import list_search_documents

    def _mkrepo(name):
        r = tmp_path / name
        r.mkdir()
        for cmd in (
            ["git", "init"],
            ["git", "config", "user.name", "Test"],
            ["git", "config", "user.email", "test@example.com"],
        ):
            subprocess.run(cmd, cwd=r, check=True, capture_output=True)
        (r / "a.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=r, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=r, check=True, capture_output=True)
        return r

    repo_a = _mkrepo("clone_a")
    repo_b = _mkrepo("clone_b")
    shared_db = tmp_path / "shared.db"
    runner = CliRunner()

    monkeypatch.chdir(repo_a)
    assert runner.invoke(app, ["add", "--db", str(shared_db), "--title", "Clone A Rule", "--body", "Local rule"]).exit_code == 0
    bundle = tmp_path / "clone_a.json"
    assert runner.invoke(app, ["export", "--format", "portable", "--db", str(shared_db), "--output", str(bundle)]).exit_code == 0

    monkeypatch.chdir(repo_b)
    imp = runner.invoke(app, ["import", str(bundle), "--yes", "--json", "--db", str(shared_db)])
    assert imp.exit_code == 0, imp.output
    assert json.loads(imp.output)["imported_decisions"] == 1

    with closing(sqlite3.connect(shared_db)) as conn:
        pid_a = find_git_project_id(conn, resolve_git_project(repo_a))
        pid_b = find_git_project_id(conn, resolve_git_project(repo_b))
        assert pid_a and pid_b and pid_a != pid_b
        assert len(list_search_documents(conn, pid_a, archived=False)) == 1
        assert len(list_search_documents(conn, pid_b, archived=False)) == 1
