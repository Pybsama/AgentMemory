"""Portable v1 writers must not publish files their own reader rejects."""

import json

import pytest
from typer.testing import CliRunner

from agentmemory.cli import app
from agentmemory.exporters import write_portable_export
from agentmemory.importers import ImportValidationError, load_portable_bundle
from agentmemory.secret_filter import SecretDetectedError


def test_combined_record_limit(tmp_path):
    decisions = [{"title": str(i), "body": "ok"} for i in range(4999)]
    errors = [{"error": "Busy", "solution": "Retry"}]
    path = tmp_path / "bundle.json"
    write_portable_export(path, decisions, errors)
    bundle = load_portable_bundle(path)
    assert len(bundle["decisions"]) == 4999 and bundle["errors"] == errors
    before = path.read_bytes()
    with pytest.raises(FileExistsError):
        write_portable_export(path, decisions, errors)
    assert path.read_bytes() == before
    other = tmp_path / "over.json"
    with pytest.raises(ValueError, match="5000"):
        write_portable_export(other, decisions, errors * 2)
    assert not other.exists()


@pytest.mark.parametrize("field,limit", [("title", 512), ("body", 32768), ("error", 1024), ("solution", 4096)])
def test_text_limits(tmp_path, field, limit):
    decisions = [{"title": "Karar", "body": "決定"}]
    errors = [{"error": "Hata", "solution": "Çözüm"}]
    group = "decisions" if field in decisions[0] else "errors"
    item = decisions[0] if group == "decisions" else errors[0]
    item[field] = "ö" * limit
    path = tmp_path / "valid.json"
    write_portable_export(path, decisions, errors)
    records = load_portable_bundle(path)
    assert records[group][0][field] == item[field]
    for value in (" ", item[field] + "x"):
        item[field] = value
        with pytest.raises(ValueError):
            write_portable_export(tmp_path / "bad.json", decisions, errors)
        assert not (tmp_path / "bad.json").exists()


def test_exact_utf8_size_includes_metadata_and_trailing_newline(tmp_path):
    limit = 8 * 1024 * 1024
    decisions = [{"title": str(i), "body": "🌍" * 32768} for i in range(63)]
    last = {"title": "Son", "body": "x"}
    decisions.append(last)
    sample = tmp_path / "sample.json"
    write_portable_export(sample, decisions, [])
    remaining = limit - sample.stat().st_size
    last["body"] += "🌍" * (remaining // 4) + "a" * (remaining % 4)
    exact = tmp_path / "exact.json"
    write_portable_export(exact, decisions, [])
    assert exact.stat().st_size == limit
    assert load_portable_bundle(exact)["decisions"][-1]["body"] == last["body"]
    last["body"] += "a"
    with pytest.raises(ValueError, match="8 MiB"):
        write_portable_export(tmp_path / "over.json", decisions, [])
    assert not (tmp_path / "over.json").exists()
    exact.write_bytes(exact.read_bytes() + b" ")
    with pytest.raises(ImportValidationError, match="8 MiB"):
        load_portable_bundle(exact)


@pytest.mark.parametrize("position", [
    {"decision_key": "only"}, {"decision_value": "only"},
    {"decision_key": "bad key", "decision_value": "example"},
])
def test_invalid_position_does_not_publish(tmp_path, position):
    with pytest.raises(ValueError):
        write_portable_export(tmp_path / "out.json", [dict(title="x", body="y", **position)], [])
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("options", [
    ["--format", "portable", "--plugin", "missing.toml"],
    ["--format", "portable", "--installed", "example"],
    ["--plugin", "missing.toml", "--installed", "example"],
    ["--format", "jsonl", "--plugin", "missing.toml"],
])
@pytest.mark.parametrize("as_json", [False, True])
def test_export_mode_conflict_precedes_io(tmp_path, options, as_json):
    db = tmp_path / "private.db"
    db.write_bytes(b"not a database")
    out = tmp_path / "out.json"
    args = ["export", "--project", "demo", "--db", str(db), "--output", str(out), *options]
    result = CliRunner().invoke(app, args + (["--json"] if as_json else []))
    assert result.exit_code == 2
    assert not out.exists() and "private.db" not in result.output
    if as_json:
        assert set(json.loads(result.output)) == {"error"}


def test_cli_oversized_decision_does_not_silently_truncate(tmp_path):
    runner = CliRunner()
    args = ["--db", str(tmp_path / "private.db"), "--project", "demo"]
    assert runner.invoke(app, ["add", *args, "--title", "Personal", "--body", "a" * 32769]).exit_code == 0
    out = tmp_path / "out.json"
    result = runner.invoke(app, ["export", *args, "--format", "portable", "--output", str(out), "--json"])
    assert result.exit_code == 2 and not out.exists()
    assert "32768" in json.loads(result.output)["error"]
    assert "Personal" not in result.output and "private.db" not in result.output


@pytest.mark.parametrize("digest", ["é" * 64, "z" * 64, None])
def test_invalid_digest_is_a_validation_error(tmp_path, digest):
    path = tmp_path / "bundle.json"
    write_portable_export(path, [{"title": "Test", "body": "ok"}], [])
    data = json.loads(path.read_bytes())
    data["integrity"]["digest"] = digest
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ImportValidationError, match="hex"):
        load_portable_bundle(path)


@pytest.mark.parametrize("raw", [b"{", b"\xff", b"[" * 2000 + b"]" * 2000])
def test_invalid_json_is_a_validation_error(tmp_path, raw):
    path = tmp_path / "invalid.json"
    path.write_bytes(raw)
    with pytest.raises(ImportValidationError):
        load_portable_bundle(path)


def test_portable_rejects_secret_after_valid_records(tmp_path):
    with pytest.raises(SecretDetectedError):
        write_portable_export(
            tmp_path / "bundle.json",
            [{"title": "Example", "body": "Safe"}],
            [{"error": "Timeout", "solution": "api_key=synthetic-test-value-42"}],
        )
    assert not list(tmp_path.iterdir())
