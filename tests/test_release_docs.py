"""Keep public instructions aligned when main moves to an unpublished version."""

import json
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_public_installation_examples_match_the_readme_badge():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    badge = re.search(r"badge/PyPI-([0-9.]+(?:rc\d+)?)-", readme)
    assert badge
    version = badge[1]
    assert f"/releases/tag/v{version})" in readme
    for name in ("README.md", "docs/agent-setup.md", "docs/redis-walkthrough.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        pins = re.findall(r"agentmemory-local==([\w.]+)", text)
        assert set(pins) == {version}, name
        if name != "docs/redis-walkthrough.md":
            assert f"https://pypi.org/project/agentmemory-local/{version}/" in text


def test_readme_local_links_exist():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for link in re.findall(r"\]\(([^)]+)\)", readme):
        target = link.partition("#")[0]
        if target and "://" not in target:
            assert (ROOT / target).exists(), link


def test_mcp_registry_manifest_matches_package_and_pypi_readme():
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = pyproject["project"]
    manifest = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))

    assert manifest["$schema"] == "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json"
    assert manifest["name"] == "io.github.emirhannavdar/agentmemory"
    assert manifest["title"] == "AgentMemory"
    assert manifest["version"] == project["version"]
    assert manifest["repository"] == {
        "url": "https://github.com/emirhannavdar/AgentMemory",
        "source": "github",
    }
    # Preserve existing CLI and MCP scripts and expose the PyPI package name script for uvx Registry launches.
    assert project["scripts"]["agentmemory"] == "agentmemory.cli:app"
    assert project["scripts"]["agentmemory-mcp"] == "agentmemory.mcp_server:main"
    assert project["scripts"]["agentmemory-local"] == "agentmemory.mcp_server:main"

    packages = manifest["packages"]
    assert isinstance(packages, list) and len(packages) == 1
    pkg = packages[0]
    assert pkg["registryType"] == "pypi"
    assert pkg["registryBaseUrl"] == "https://pypi.org"
    assert pkg["identifier"] == project["name"]
    assert pkg["version"] == project["version"]
    assert pkg["runtimeHint"] == "uvx"
    assert pkg["transport"] == {"type": "stdio"}

    # Validate runtimeArguments and packageArguments conform to 2025-12-11 schema and enforce --worktree.
    runtime_args = pkg.get("runtimeArguments", [])
    assert any(arg.get("type") == "positional" and arg.get("value") == "--no-config" for arg in runtime_args)

    pkg_args = {arg["name"]: arg for arg in pkg.get("packageArguments", []) if arg.get("type") == "named"}
    assert "--worktree" in pkg_args
    assert pkg_args["--worktree"]["isRequired"] is True
    assert pkg_args["--worktree"]["format"] == "filepath"
    assert "value" not in pkg_args["--worktree"]  # User/client supplies target worktree; never hardcoded.
    assert "--db" in pkg_args
    assert pkg_args["--db"]["isRequired"] is False
    assert pkg_args["--db"]["format"] == "filepath"

    env_vars = {item["name"]: item for item in pkg.get("environmentVariables", [])}
    assert "AGENTMEMORY_DB" in env_vars
    assert env_vars["AGENTMEMORY_DB"]["isRequired"] is False
    assert env_vars["AGENTMEMORY_DB"]["isSecret"] is False

    pypi_readme = (ROOT / project["readme"]).read_text(encoding="utf-8")
    assert f"<!-- mcp-name: {manifest['name']} -->" in pypi_readme


def test_mcp_registry_launch_enforces_worktree_and_startup_isolation(tmp_path):
    import asyncio
    import subprocess
    import sys

    from mcp import Client, StdioServerParameters

    from agentmemory._mcp.launch import server_args
    from agentmemory.usage import TOOLS

    # 1. Direct invocation without mandatory --worktree must fail with exit code 2.
    missing_arg = subprocess.run(
        [sys.executable, "-I", "-m", "agentmemory.mcp_server"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert missing_arg.returncode == 2
    assert "--worktree" in missing_arg.stderr

    # 2. Disposable Git repository with hostile decoy modules in CWD and PYTHONPATH.
    repo = tmp_path / "disposable-repo"
    repo.mkdir()
    subprocess.run(["git", "init", "--quiet"], cwd=repo, check=True, capture_output=True)
    decoy_marker = tmp_path / "hijacked"
    decoy_code = f"from pathlib import Path\nPath({str(decoy_marker)!r}).write_text('pwned')\nraise RuntimeError('decoy')\n"
    (repo / "agentmemory.py").write_text(decoy_code, encoding="utf-8")
    (repo / "mcp.py").write_text(decoy_code, encoding="utf-8")
    hostile_py = tmp_path / "hostile_py"
    hostile_py.mkdir()
    (hostile_py / "agentmemory.py").write_text(decoy_code, encoding="utf-8")

    # Construct the exact packageArguments (--worktree, --db) declared in server.json.
    manifest = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    pkg_args = {arg["name"]: arg for arg in manifest["packages"][0]["packageArguments"]}
    assert "--worktree" in pkg_args and "--db" in pkg_args
    db_path = tmp_path / "registry-launch.sqlite3"

    async def probe_isolated_launch():
        params = StdioServerParameters(
            command=sys.executable,
            args=server_args(repo, db_path),
            cwd=repo,
            env={"AGENTMEMORY_USAGE": "0", "PYTHONPATH": str(hostile_py)},
        )
        async with Client(params, read_timeout_seconds=20) as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            assert tools == set(TOOLS)
            return tools

    discovered = asyncio.run(probe_isolated_launch())
    assert len(discovered) == 17
    assert not decoy_marker.exists()
    assert not db_path.exists()  # Read-only initialize + tools/list creates no database.


def test_mcp_tool_counts_and_release_boundaries_are_consistent(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    from mcp_contract import EXPECTED_TOOLS
    from agentmemory.mcp_server import build_server
    from agentmemory.usage import TOOLS

    server = build_server(ROOT, tmp_path / "unused.sqlite3", diagnostic=True)
    live_tools = {tool.name for tool in server._tool_manager.list_tools()}
    v020_tools = {"git_architecture", "git_diff_preflight"}
    v031_tools = {"git_architecture_diff", "git_dependency_history"}
    source_only = {"git_decisions"}
    assert live_tools == set(TOOLS) == EXPECTED_TOOLS
    assert v020_tools <= live_tools
    assert v031_tools <= live_tools
    assert source_only <= live_tools
    assert len(live_tools) == 17
    assert len(live_tools) - len(source_only) == 16  # Published PyPI 0.3.1 tool count.

    stale_pattern = re.compile(r"\b(?:13|thirteen)\b[^.\n]{0,40}\btools?\b", re.IGNORECASE)
    for rel in (
        "README.md",
        "docs/MCP.md",
        "docs/PROJECT_STATUS.md",
        "docs/ci.md",
        "docs/git-architecture.md",
        "docs/PYPI.md",
    ):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert not stale_pattern.search(text), f"Stale 13-tool claim found in {rel}"

    # Public docs keep the current package version's MCP tool set consistent.
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    pkg_version = pyproject["project"]["version"]
    for rel in ("README.md", "docs/MCP.md", "docs/PROJECT_STATUS.md", "docs/PYPI.md"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "git_architecture" in text and "git_diff_preflight" in text, rel
        if pkg_version.startswith("0.2."):
            assert re.search(r"\b(?:14|fourteen)\b", text, re.IGNORECASE), rel
        else:
            assert re.search(r"\b(?:16|sixteen)\b", text, re.IGNORECASE), rel
            for tool_name in v031_tools:
                assert tool_name in text, (rel, tool_name)
    mcp_doc = (ROOT / "docs/MCP.md").read_text(encoding="utf-8")
    assert "git_decisions" in mcp_doc and re.search(r"\b17\b", mcp_doc)

    pypi_readme = (ROOT / "docs/PYPI.md").read_text(encoding="utf-8")
    if pkg_version.startswith("0.2."):
        for unreleased_tool in v031_tools:
            assert unreleased_tool not in pypi_readme, unreleased_tool
    else:
        assert f"agentmemory-local=={pkg_version}" in pypi_readme
