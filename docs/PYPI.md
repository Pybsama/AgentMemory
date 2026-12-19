# AgentMemory

Did the team remove Redis, or did someone forget to add it? Give your coding agent Git evidence, historical risk, architecture maps, and diff preflight checks before it edits code. AgentMemory traces dependency changes to commits, detects reintroduced removals and reverted blobs, maps module/package dependency cycles, and keeps reviewed decisions in local SQLite.

Linked worktrees share saved memory. Each worktree has its own Git scan. Independent clones have separate identities. A new agent session can resume from a checkpoint ID.

## Install AgentMemory

Use Python 3.12 or newer, Git, and [uv](https://docs.astral.sh/uv/) or a persistent virtual environment.

```sh
uv tool install agentmemory-local==0.3.1
agentmemory doctor --mcp
```

Or with pip in a dedicated virtual environment:

```sh
python -m pip install agentmemory-local==0.3.1
agentmemory doctor --mcp
```

You can also launch the read/write MCP server directly with `uvx`:

```sh
uvx --no-config agentmemory-local==0.3.1 --worktree /absolute/path/to/your/git-worktree
```

Run the diagnostic and the following commands in the Git worktree you want to inspect.

## Try Git Intelligence

```sh
agentmemory git scan --dry-run
agentmemory git scan --limit 200
agentmemory git preflight --staged
agentmemory git risk --file pyproject.toml
agentmemory git architecture
agentmemory git architecture --compare
agentmemory git dependency-history redis
agentmemory git branches
agentmemory git findings --kind dependency
agentmemory git onboarding
agentmemory dashboard
```

The scan stores observations from committed code locally (`FORMAT = 11`; when upgrading from `0.2.0`, run `agentmemory git scan` once to refresh saved scans — saved decisions, Error Memory, and backups are preserved). The default window can miss older changes. A dependency change or revert tells you what changed, not why; review the commit before recording a decision. Diff preflight inspects staged, working-tree, or `--base <ref>` edits without persisting raw diff hunks or reading untracked files.

## New in 0.3.1

Use `agentmemory export --format portable --output bundle.json --json` to get a machine-readable summary. Validate the file at its destination with `agentmemory import bundle.json --dry-run`. Portable exports enforce the same record, field and UTF-8 limits as imports. Conflicting export modes fail before any file is created.

## Included since 0.3.0

- **Decision Guardrails** — Opt-in, deterministic TOML rules (`type = "guardrail"`) for manifest dependencies and static module/package boundaries evaluated across `health`, `git preflight`, `git preflight --staged`, MCP, and Dashboard.
- **Local Branch History Preview** — Read-only `agentmemory git branches` inspecting commits unique to other local `refs/heads/*` branches outside `HEAD`.
- **Portable Memory Export & Import** — `agentmemory export --format portable` and `agentmemory import --dry-run` with `schema_version = 1`, Error Memory support, canonical SHA-256 integrity checks, secret filtering, and single-transaction rollback.
- **Dependency & Architecture Evolution** — Chronological `git dependency-history`, saved scan `git architecture --compare`, JS/TS relative imports, npm declaration groups (`dependencies`, `devDependencies`, `peerDependencies`, `optionalDependencies`), Python CLI script discovery, and persistent HEAD vs historical scan coverage breakdowns.
- **CLI, Setup & Dashboard Improvements** — `agentmemory setup --client vscode` (`.vscode/mcp.json`), `agentmemory setup --uvx`, `--dry-run` preview, `agentmemory doctor --json`, `agentmemory cleanup --report [--json]`, `git branches --only-diverged`, `plugin list --json` / `plugin validate --json`, Dashboard Memory health **Copy CLI command** button, community TOML plugin examples, and Dashboard 60-result palette overflow hint.

## Connect an agent

Run `agentmemory setup --client codex` (or `claude` / `cursor` / `vscode`; add `--uvx` for `uvx` launch mode) in the target worktree. Restart your client and approve the project server if prompted. The `0.3.1` local MCP server exposes **16 tools** (`0.2.0` exposed 14), including nine read-only Git tools (`git_overview`, `git_findings`, `git_explain`, `git_onboarding`, `git_preflight`, `git_diff_preflight`, `git_architecture`, `git_architecture_diff`, and `git_dependency_history`) alongside decision, error, and session checkpoint tools. Try asking your agent:

> Before editing, run git_diff_preflight on my staged changes and check saved Git findings for Redis. Cite the commit and manifest if available. If there is no evidence, say so. Do not save a decision.

To revisit a decision later, ask the agent to save a checkpoint and return its ID. Supply that ID in a fresh session. Ask for changes since the checkpoint or run `agentmemory session changes --checkpoint-id CHECKPOINT_ID`.

```sh
agentmemory health --json
```

Keep the loopback dashboard link private. The database and backups are plaintext. Retrieved content can be sent to the model configured in your agent. Optional semantic search uses a separate local CPU model download. No paid embedding service or cloud backend is required.

[Git Intelligence](https://github.com/emirhannavdar/AgentMemory/blob/main/docs/git-history-intelligence.md) | [Git Architecture](https://github.com/emirhannavdar/AgentMemory/blob/main/docs/git-architecture.md) | [Preflight & Risk](https://github.com/emirhannavdar/AgentMemory/blob/main/docs/preflight.md) | [Installation](https://github.com/emirhannavdar/AgentMemory/blob/main/docs/agent-setup.md) | [Security](https://github.com/emirhannavdar/AgentMemory/blob/main/SECURITY.md) | [Issues](https://github.com/emirhannavdar/AgentMemory/issues)

<!-- mcp-name: io.github.emirhannavdar/agentmemory -->
