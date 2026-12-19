# Install AgentMemory MCP Server (for Cline & Coding Agents)

AgentMemory (`agentmemory-local`) is a local-first SQLite/FTS5 project memory and Git Intelligence stdio MCP server. It requires **Python 3.12+**, **Git**, and **[uv](https://docs.astral.sh/uv/)** (no API key, cloud account, or telemetry).

## 1. Prerequisites check

Confirm the target workspace is a local Git worktree and that `uv` is available:

```sh
git rev-parse --show-toplevel
uv --version
```

Record the absolute path returned by `git rev-parse --show-toplevel` as `<WORKTREE_PATH>`.

## 2. Recommended installation (`uvx` isolated stdio launch)

Add the following entry to the MCP client's server configuration (for example Cline's `cline_mcp_settings.json`, Cursor's `.cursor/mcp.json`, or Claude Code's `.mcp.json`), replacing `<WORKTREE_PATH>` with the absolute Git worktree path:

```json
{
  "mcpServers": {
    "agentmemory": {
      "command": "uvx",
      "args": [
        "--no-config",
        "--from",
        "agentmemory-local==0.3.1",
        "python",
        "-I",
        "-m",
        "agentmemory.mcp_server",
        "--worktree",
        "<WORKTREE_PATH>"
      ]
    }
  }
}
```

For VS Code (`.vscode/mcp.json`), use `"servers"` and `"type": "stdio"`:

```json
{
  "servers": {
    "agentmemory": {
      "type": "stdio",
      "command": "uvx",
      "args": [
        "--no-config",
        "--from",
        "agentmemory-local==0.3.1",
        "python",
        "-I",
        "-m",
        "agentmemory.mcp_server",
        "--worktree",
        "<WORKTREE_PATH>"
      ]
    }
  }
}
```

Optional custom database path outside the repository: append `"--db", "<ABSOLUTE_SQLITE_PATH>"` to `args` or set `AGENTMEMORY_DB`.

## 3. Alternative CLI tool install & automated client setup

```sh
uv tool install agentmemory-local==0.3.1
agentmemory doctor --mcp --json
```

For supported worktree-scoped clients (`codex`, `claude`, `cursor`, `vscode`):

```sh
agentmemory setup --client vscode --uvx --dry-run
agentmemory setup --client vscode --uvx
```

## 4. Verify without creating a database

1. Run `agentmemory doctor --mcp --json` inside `<WORKTREE_PATH>` and confirm `"ok": true` and `MCP stdio` status `"PASS"` (16 tools in `0.3.1`).
2. Reload the client / MCP server list and call `memory_search` with a read-only query to confirm connectivity without writing test records.
3. To enable read-only Git Intelligence tools (`git_overview`, `git_findings`, `git_preflight`, `git_diff_preflight`, `git_architecture`, `git_architecture_diff`, `git_dependency_history`), ask the user to run `agentmemory git scan --limit 200` inside `<WORKTREE_PATH>`. MCP calls never trigger implicit scans or `git fetch`.
