import json
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agentmemory._cli import setup as setup_cli
from agentmemory.cli import app
from agentmemory import client_config
from agentmemory.client_config import CONFIG_PATHS
from agentmemory.project import run_git


pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="Setup requires a Git worktree.")


def init_worktree(path: Path) -> Path:
    path.mkdir()
    run_git(path, "init", "--quiet").check_returncode()
    return path.resolve()


def read_servers(path: Path, client: str) -> dict:
    text = path.read_text(encoding="utf-8")
    if client == "codex":
        return tomllib.loads(text)["mcp_servers"]
    return json.loads(text)["servers" if client == "vscode" else "mcpServers"]


def _json_key(client: str) -> str:
    return "servers" if client == "vscode" else "mcpServers"


@pytest.mark.parametrize("client", ["codex", "claude", "cursor", "vscode"])
def test_setup_registers_only_the_target_worktree_and_can_be_repeated(tmp_path, client):
    root = init_worktree(tmp_path / "target with spaces")
    (root / "agentmemory.py").write_text("raise ImportError('project module')", encoding="utf-8")
    relative = CONFIG_PATHS[client]
    config = root / relative
    config.parent.mkdir(exist_ok=True)
    existing = (
        '# Keep this comment\n[mcp_servers.other]\ncommand = "other"\n'
        if client == "codex"
        else json.dumps({_json_key(client): {"other": {"command": "other"}}, "custom": True})
    )
    config.write_text(existing, encoding="utf-8")
    other = init_worktree(tmp_path / "other checkout")
    database = tmp_path / "explicit.sqlite3"
    runner = CliRunner()
    args = ["setup", "--client", client, "--worktree", str(root), "--db", str(database)]
    if client == "claude":
        nested = root / "subdirectory"
        nested.mkdir()
        args[4] = str(nested)

    result = runner.invoke(app, args)

    assert result.exit_code == 0, result.output
    assert "[PASS] MCP stdio" in result.output
    assert "Registered AgentMemory" in result.output
    servers = read_servers(config, client)
    assert servers["other"]["command"] == "other"
    registered = servers["agentmemory"]
    assert registered["command"] == sys.executable
    assert registered["args"] == [
        "-I", "-m", "agentmemory.mcp_server", "--worktree", str(root), "--db", str(database),
    ]
    if client in ("claude", "vscode"):
        assert registered["type"] == "stdio"
    if client == "codex":
        assert config.read_text(encoding="utf-8").startswith(existing)
    else:
        assert json.loads(config.read_text(encoding="utf-8"))["custom"] is True
    assert run_git(root, "check-ignore", "-q", "--", relative).returncode == 0
    assert not (other / relative).exists()
    assert not database.exists()
    subprocess.run(
        [registered["command"], *registered["args"], "--help"],
        cwd=root, check=True, timeout=20, capture_output=True,
    )
    before = config.read_bytes()
    again = runner.invoke(app, args)
    assert again.exit_code == 0, again.output
    assert "Verified existing registration" in again.output
    assert config.read_bytes() == before


@pytest.mark.parametrize("client", ["codex", "claude", "cursor", "vscode"])
@pytest.mark.parametrize("explicit_db", [True, False])
def test_setup_upgrades_only_matching_legacy_args(tmp_path, monkeypatch, client, explicit_db):
    root = init_worktree(tmp_path / "project")
    config = root / CONFIG_PATHS[client]
    config.parent.mkdir(exist_ok=True)
    database = tmp_path / "memory.sqlite3"
    legacy = ["-m", "agentmemory.mcp_server", "--worktree", str(root)]
    if explicit_db:
        legacy.extend(["--db", str(database)])
    entry = {"command": sys.executable, "args": legacy}
    if client == "codex":
        original = (
            f'# preserve\n[mcp_servers.agentmemory]\ncommand = {json.dumps(sys.executable)}\n'
            f'args = {json.dumps(legacy, ensure_ascii=False)}\n'
        )
    else:
        original = json.dumps({_json_key(client): {"agentmemory": entry}, "custom": True})
    config.write_text(original, encoding="utf-8")
    before = config.read_bytes()
    monkeypatch.setattr(setup_cli, "installation_checks", lambda *args, **kwargs: [])
    setup = ["setup", "--client", client, "--worktree", str(root)]
    runner = CliRunner()
    mismatch = runner.invoke(app, [*setup, "--db", str(tmp_path / "other.sqlite3")])
    assert mismatch.exit_code == 1
    assert config.read_bytes() == before
    if explicit_db:
        setup.extend(["--db", str(database)])
    result = runner.invoke(app, setup)
    assert result.exit_code == 0, result.output
    assert read_servers(config, client)["agentmemory"] == {**entry, "args": ["-I", *legacy]}
    if client == "codex":
        assert config.read_bytes() == before.replace(b'args = [', b'args = ["-I", ')
    else:
        assert json.loads(config.read_bytes())["custom"] is True
    updated = config.read_bytes()
    assert runner.invoke(app, setup).exit_code == 0
    assert config.read_bytes() == updated


@pytest.mark.parametrize("client", ["codex", "claude", "cursor", "vscode"])
def test_setup_does_not_overwrite_an_existing_registration(tmp_path, monkeypatch, client):
    root = init_worktree(tmp_path / "target")
    config = root / CONFIG_PATHS[client]
    config.parent.mkdir(exist_ok=True)
    original = (
        b'[mcp_servers.agentmemory]\ncommand = "different"\n'
        if client == "codex"
        else json.dumps({_json_key(client): {"agentmemory": {"command": "different"}}}).encode("utf-8")
    )
    config.write_bytes(original)
    monkeypatch.setattr(setup_cli, "installation_checks", lambda *args, **kwargs: [])

    result = CliRunner().invoke(app, ["setup", "--client", client, "--worktree", str(root)])

    assert result.exit_code == 1
    assert "registration already exists" in result.output
    assert config.read_bytes() == original


def test_setup_preserves_tracked_client_configuration(tmp_path, monkeypatch):
    root = init_worktree(tmp_path / "target")
    config = root / CONFIG_PATHS["codex"]
    config.parent.mkdir()
    config.write_bytes(b"# Shared configuration\n")
    run_git(root, "add", "--", CONFIG_PATHS["codex"]).check_returncode()
    monkeypatch.setattr(setup_cli, "installation_checks", lambda *args, **kwargs: [])

    result = CliRunner().invoke(app, ["setup", "--client", "codex", "--worktree", str(root)])

    assert result.exit_code == 1
    assert "tracked by Git" in result.output
    assert config.read_bytes() == b"# Shared configuration\n"


def test_setup_reports_denied_registration_without_creating_config(tmp_path, monkeypatch):
    root = init_worktree(tmp_path / "target")
    config = root / CONFIG_PATHS["codex"]
    monkeypatch.setattr(setup_cli, "installation_checks", lambda *args, **kwargs: [])

    def deny_write(*args):
        raise PermissionError

    monkeypatch.setattr(client_config, "_exclude_local_config", deny_write)

    result = CliRunner().invoke(app, ["setup", "--client", "codex", "--worktree", str(root)])

    assert result.exit_code == 1
    assert ".codex/config.toml" in result.output
    assert "approval flow for the setup command" in result.output
    assert not config.exists()


@pytest.mark.parametrize("client", ["codex", "claude", "cursor", "vscode"])
def test_setup_dry_run_previews_without_writing_config_or_git_exclude(tmp_path, monkeypatch, client):
    root = init_worktree(tmp_path / "dry-run-project")
    config = root / CONFIG_PATHS[client]
    exclude = root / ".git" / "info" / "exclude"
    before_exclude = exclude.read_bytes() if exclude.exists() else None
    fake_uvx = str((tmp_path / "uvx-bin").resolve())
    monkeypatch.setattr(setup_cli, "uvx_executable", lambda: fake_uvx)
    called = {"checks": False, "download": False}
    monkeypatch.setattr(setup_cli, "installation_checks", lambda *a, **kw: called.__setitem__("checks", True) or [])
    monkeypatch.setattr(setup_cli, "download_model", lambda: called.__setitem__("download", True))

    database = tmp_path / "custom.sqlite3"
    result = CliRunner().invoke(
        app,
        ["setup", "--client", client, "--worktree", str(root), "--db", str(database), "--uvx", "--dry-run"],
    )

    assert result.exit_code == 0, result.output
    assert "[DRY RUN] Would register AgentMemory" in result.output
    assert fake_uvx in result.output
    args_line = next(line for line in result.output.splitlines() if line.startswith("Args: "))
    parsed_args = json.loads(args_line.removeprefix("Args: "))
    assert "--no-config" in parsed_args
    assert "-I" in parsed_args
    assert str(root) in parsed_args
    assert str(database.resolve()) in parsed_args
    assert not config.exists()
    assert (exclude.read_bytes() if exclude.exists() else None) == before_exclude
    assert not called["checks"] and not called["download"]


@pytest.mark.parametrize("client", ["codex", "claude", "cursor", "vscode"])
def test_setup_uvx_registers_isolated_command_and_preserves_other_entries(tmp_path, monkeypatch, client):
    root = init_worktree(tmp_path / "uvx-project")
    relative = CONFIG_PATHS[client]
    config = root / relative
    config.parent.mkdir(exist_ok=True)
    existing = (
        '# keep\n[mcp_servers.other]\ncommand = "other"\n'
        if client == "codex"
        else json.dumps({_json_key(client): {"other": {"command": "other"}}, "custom": True})
    )
    config.write_text(existing, encoding="utf-8")
    fake_uvx = str((tmp_path / "uvx-bin").resolve())
    monkeypatch.setattr(setup_cli, "uvx_executable", lambda: fake_uvx)
    monkeypatch.setattr(setup_cli, "installation_checks", lambda *args, **kwargs: [])
    database = tmp_path / "uvx.sqlite3"

    runner = CliRunner()
    args = ["setup", "--client", client, "--worktree", str(root), "--db", str(database), "--uvx"]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert "Registered AgentMemory" in result.output

    servers = read_servers(config, client)
    assert servers["other"]["command"] == "other"
    registered = servers["agentmemory"]
    assert registered["command"] == fake_uvx
    assert registered["args"][:8] == [
        "--no-config",
        "--from",
        registered["args"][2],
        "python",
        "-I",
        "-m",
        "agentmemory.mcp_server",
        "--worktree",
    ]
    assert registered["args"][2].startswith("agentmemory-local==")
    assert registered["args"][8:] == [str(root), "--db", str(database.resolve())]
    assert run_git(root, "check-ignore", "-q", "--", relative).returncode == 0

    # Dry-run on an already matching registration reports already matches and touches nothing.
    before = config.read_bytes()
    dry = runner.invoke(app, [*args, "--dry-run"])
    assert dry.exit_code == 0, dry.output
    assert "Already matches existing registration" in dry.output
    assert config.read_bytes() == before


def test_setup_uvx_fails_cleanly_when_uvx_is_missing(tmp_path, monkeypatch):
    root = init_worktree(tmp_path / "no-uvx")
    config = root / CONFIG_PATHS["codex"]
    monkeypatch.setattr(setup_cli, "uvx_executable", lambda: None)
    monkeypatch.setattr(setup_cli, "installation_checks", lambda *args, **kwargs: [])

    result = CliRunner().invoke(app, ["setup", "--client", "codex", "--worktree", str(root), "--uvx"])

    assert result.exit_code == 1
    assert "uvx was not found on PATH" in result.output
    assert not config.exists()


def test_setup_dry_run_still_rejects_tracked_config(tmp_path, monkeypatch):
    root = init_worktree(tmp_path / "tracked-dry-run")
    config = root / CONFIG_PATHS["codex"]
    config.parent.mkdir()
    config.write_bytes(b"# Shared\n")
    run_git(root, "add", "--", CONFIG_PATHS["codex"]).check_returncode()
    monkeypatch.setattr(setup_cli, "uvx_executable", lambda: "uvx")

    result = CliRunner().invoke(app, ["setup", "--client", "codex", "--worktree", str(root), "--uvx", "--dry-run"])

    assert result.exit_code == 1
    assert "tracked by Git" in result.output
    assert config.read_bytes() == b"# Shared\n"


@pytest.mark.parametrize("client", ["codex", "claude", "cursor", "vscode"])
def test_setup_remove_round_trip_preserves_siblings_and_is_idempotent(tmp_path, monkeypatch, client):
    root = init_worktree(tmp_path / f"remove-{client}")
    relative = CONFIG_PATHS[client]
    config = root / relative
    config.parent.mkdir(exist_ok=True)
    if client == "codex":
        existing = '# keep\n[mcp_servers.other]\ncommand = "other"\nargs = ["--flag"]\n'
    else:
        existing = json.dumps({_json_key(client): {"other": {"command": "other"}}, "custom": True})
    config.write_text(existing, encoding="utf-8")
    database = tmp_path / "memory.sqlite3"
    database.write_bytes(b"keep-db")
    monkeypatch.setattr(setup_cli, "installation_checks", lambda *args, **kwargs: [])
    runner = CliRunner()

    reg = runner.invoke(app, ["setup", "--client", client, "--worktree", str(root), "--db", str(database)])
    assert reg.exit_code == 0, reg.output
    registered_bytes = config.read_bytes()
    assert "agentmemory" in read_servers(config, client)

    # Dry-run leaves disk byte-identical.
    dry = runner.invoke(app, ["setup", "--client", client, "--worktree", str(root), "--remove", "--dry-run"])
    assert dry.exit_code == 0, dry.output
    assert "[DRY RUN] Would remove AgentMemory" in dry.output
    assert config.read_bytes() == registered_bytes

    # Actual removal strips only agentmemory and preserves siblings/settings/DB.
    rem = runner.invoke(app, ["setup", "--client", client, "--worktree", str(root), "--remove"])
    assert rem.exit_code == 0, rem.output
    assert "Removed AgentMemory" in rem.output
    servers = read_servers(config, client)
    assert "agentmemory" not in servers
    assert servers["other"]["command"] == "other"
    if client == "codex":
        assert "# keep" in config.read_text(encoding="utf-8")
    else:
        assert json.loads(config.read_text(encoding="utf-8"))["custom"] is True
    assert database.read_bytes() == b"keep-db"

    # Repeat removal is idempotent and dry-run reports nothing found.
    after_remove = config.read_bytes()
    again = runner.invoke(app, ["setup", "--client", client, "--worktree", str(root), "--remove"])
    assert again.exit_code == 0, again.output
    assert "No AgentMemory registration found" in again.output
    assert config.read_bytes() == after_remove

    dry_absent = runner.invoke(app, ["setup", "--client", client, "--worktree", str(root), "--remove", "--dry-run"])
    assert dry_absent.exit_code == 0, dry_absent.output
    assert "[DRY RUN] No AgentMemory registration found" in dry_absent.output
    assert config.read_bytes() == after_remove


@pytest.mark.parametrize("client", ["codex", "claude", "cursor", "vscode"])
def test_setup_remove_missing_config_is_idempotent_without_creating_files(tmp_path, client):
    root = init_worktree(tmp_path / f"missing-{client}")
    config = root / CONFIG_PATHS[client]
    result = CliRunner().invoke(app, ["setup", "--client", client, "--worktree", str(root), "--remove"])
    assert result.exit_code == 0, result.output
    assert "No AgentMemory registration found" in result.output
    assert not config.exists()


@pytest.mark.parametrize("flag", ["--semantic", "--uvx"])
def test_setup_remove_rejects_incompatible_flags(tmp_path, flag):
    root = init_worktree(tmp_path / f"conflict-{flag.lstrip('-')}")
    result = CliRunner().invoke(app, ["setup", "--client", "codex", "--worktree", str(root), "--remove", flag])
    assert result.exit_code == 2
    assert "Cannot combine --remove" in result.output


def test_setup_remove_refuses_tracked_config(tmp_path):
    root = init_worktree(tmp_path / "tracked-remove")
    config = root / CONFIG_PATHS["codex"]
    config.parent.mkdir()
    original = b'[mcp_servers.agentmemory]\ncommand = "x"\n'
    config.write_bytes(original)
    run_git(root, "add", "--", CONFIG_PATHS["codex"]).check_returncode()

    result = CliRunner().invoke(app, ["setup", "--client", "codex", "--worktree", str(root), "--remove"])
    assert result.exit_code == 1
    assert "tracked by Git" in result.output
    assert config.read_bytes() == original


def test_setup_remove_refuses_symlink_config(tmp_path):
    root = init_worktree(tmp_path / "symlink-remove")
    target = tmp_path / "outside.json"
    original = json.dumps({"mcpServers": {"agentmemory": {"command": "x"}}}).encode("utf-8")
    target.write_bytes(original)
    config = root / CONFIG_PATHS["claude"]
    config.symlink_to(target)

    result = CliRunner().invoke(app, ["setup", "--client", "claude", "--worktree", str(root), "--remove"])
    assert result.exit_code == 1
    assert "redirected" in result.output
    assert target.read_bytes() == original


@pytest.mark.parametrize("client,payload", [
    ("codex", b"[mcp_servers.agentmemory\ncommand = broken"),
    ("claude", b"{not json"),
    ("codex", b'mcp_servers = { agentmemory = { command = "x" } }\n'),
])
def test_setup_remove_refuses_malformed_or_inline_configs(tmp_path, client, payload):
    root = init_worktree(tmp_path / f"bad-{client}-{len(payload)}")
    config = root / CONFIG_PATHS[client]
    config.parent.mkdir(exist_ok=True)
    config.write_bytes(payload)

    result = CliRunner().invoke(app, ["setup", "--client", client, "--worktree", str(root), "--remove"])
    assert result.exit_code == 1
    assert config.read_bytes() == payload
