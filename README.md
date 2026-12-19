# AgentMemory

[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-emirhannavdar-agentmemory-79e0f3b4/badge.svg)](https://www.tensorblock.co/mcp/servers/github-emirhannavdar-agentmemory-79e0f3b4) [![AgentMemory MCP server on Glama](https://glama.ai/mcp/servers/emirhannavdar/AgentMemory/badges/score.svg)](https://glama.ai/mcp/servers/emirhannavdar/AgentMemory)

[![PyPI stable](https://img.shields.io/badge/PyPI-0.3.1-147d68)](https://pypi.org/project/agentmemory-local/0.3.1/) [![MCP Registry](https://img.shields.io/badge/MCP%20Registry-0.3.1-0f766e)](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.emirhannavdar%2Fagentmemory/versions/0.3.1) [![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776ab)](https://pypi.org/project/agentmemory-local/0.3.1/) [![CI](https://github.com/emirhannavdar/AgentMemory/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/emirhannavdar/AgentMemory/actions/workflows/ci.yml) [![MIT license](https://img.shields.io/badge/license-MIT-555)](LICENSE)

**Stop your coding agent from reintroducing reverted code, breaking dependency cycles, or ignoring past decisions.**

Before your first saved conversation, AgentMemory scans local Git history to flag risky files, map module/package dependency cycles, and catch reintroduced dependencies or reverted blobs in your staged diff. Review the evidence, save your reasoning, and pass checkpoints across sessions. If a supporting file changes, the next agent gets a `needs_review` flag instead of stale advice.

[Before you edit](#before-you-change-the-cache) · [Quick start](#quick-start) · [Connect an agent](#connect-an-agent) · [Session handoff](#try-a-handoff) · [Contribute](#contribute) · [Discussions](https://github.com/emirhannavdar/AgentMemory/discussions)

**[New in 0.3.1](https://github.com/emirhannavdar/AgentMemory/releases/tag/v0.3.1)** · Portable exports now check import limits before writing. Add `--json` to get [record counts and a checksum](docs/database-backup.md#export-summaries-031) without printing your decisions.

### 30-second overview

| Capability | What it gives your coding agent | Availability |
| --- | --- | --- |
| **Git Diff Preflight & Reintroduction Checks** | Reviews `--staged`, `--working-tree`, and `--base` diffs for removed dependencies, exact reverted blobs, deleted files, and linked decisions without storing raw diff hunks (`git_diff_preflight`). | PyPI `0.3.1` |
| **Decision Guardrails** | Opt-in deterministic TOML rules (`type = "guardrail"`) for manifest dependencies and static module/package boundaries evaluated across `health`, `git preflight`, MCP, and Dashboard. | PyPI `0.3.1` |
| **Git Architecture & Dependency Evolution** | Extracts directed package/module edges (Python + JS/TS relative imports), exact Tarjan SCC cycles, saved architecture diffs (`git_architecture_diff`), and chronological dependency timelines (`git_dependency_history`). | PyPI `0.3.1` |
| **Historical Change Risk** | Surfaces repeated fixes, reversals, linked errors, and stale decisions per file with file-level coverage tracking; keeps genuinely incomplete coverage explicitly `unknown` (`git risk`). | PyPI `0.3.1` |
| **Cross-Agent Session Handoff** | Shares decisions, error fixes, and checkpoints across Codex, Claude Code, Cursor, and VS Code (`.vscode/mcp.json`) with worktree/clone isolation and strict UTF-8 byte budgets (`16` MCP tools). | PyPI `0.3.1` |
| **Local-First SQLite + Portable Bundles** | One local SQLite/FTS5 database, optional CPU embeddings, loopback web dashboard, and versioned SHA-256-checked portable export/import — no cloud service, API key, or telemetry. | PyPI `0.3.1` |

```sh
uv tool install agentmemory-local==0.3.1
agentmemory setup --client codex        # or claude / cursor / vscode
agentmemory git scan --limit 200
agentmemory git preflight --staged      # review staged edits before committing
agentmemory dashboard
```

> Or run the MCP stdio server directly via `uvx --no-config agentmemory-local==0.3.1 --worktree /absolute/path/to/your/git-worktree`.

<details>
<summary>How AgentMemory compares to plain Markdown notes and hosted memory services</summary>

| Dimension | Plain `AGENTS.md` / notes | Hosted cloud memory APIs | AgentMemory |
| --- | --- | --- | --- |
| Storage & privacy | Local static files | Typically remote service & API credentials (some offer self-hosting) | Local SQLite/FTS5; zero mandatory cloud or telemetry |
| Freshness checks | Manual | Varies by provider; usually not bound to local Git working-tree digests | Checks decision file SHA-256 & checkpoint Git ancestry; withholds stale advice |
| Pre-edit repository history | None | Varies; primarily stores conversations or extracted facts | Reads local Git commits, reverts, workspaces & architecture |
| Worktree & clone isolation | Shared repo text | Typically scoped by account, user, or project ID | Linked worktrees share decisions; separate clones stay isolated |
| Context size control | Full file loaded | Varies by provider (often top-k retrieval or token limits) | Deterministic 1,024–32,768 UTF-8 byte budgets with omission counts |

</details>

## Before you change the cache

Imagine a new session suggests adding Redis to speed up the catalog. A teammate already tried that and reverted it after an offline worker failed. How would the agent know?

1. **Get oriented.** After you scan the worktree, `git_onboarding` gives the agent a map of the project from the saved snapshot.
2. **Check the files or staged diff.** `git_preflight` and `git_diff_preflight` surface the earlier removal or reversal, a linked error, and the test that imports the renamed module. Check the commit and the saved rationale before reintroducing Redis. A revert alone cannot explain why it happened.
3. **Pass the decision forward.** Link the decision to a checkpoint. Another session using the same database can resume it. A changed manifest flags the decision for review. Linked worktrees share decisions but scan separately. An independent clone starts with its own memory.

After [installation](#quick-start), try the CLI equivalents in your project. Substitute paths that exist in your checkout.

```sh
agentmemory git scan --limit 200
agentmemory git onboarding
agentmemory git preflight --file services/catalog.py --file pyproject.toml
agentmemory git preflight --staged
```

![Review a changed manifest, an offline worker failure and a catalog test in the local RC4 dashboard](docs/assets/rc4-preflight.png)

For an agent, start with `git_onboarding`, call `git_preflight` before editing, and run `git_diff_preflight` on staged or working-tree changes before committing. All read the local scan without silently refreshing it. [CLI and dashboard guide](docs/preflight.md) · [Eight measured scenarios](docs/preflight-benchmark.md)

### Historical risk analysis

Before changing a file, check for earlier reversals, repeated fixes, and unresolved decisions. Run `agentmemory git risk --file services/catalog.py` after a scan, or pass `include_risk: true` to `git_preflight`. The report includes reasons, file-level coverage status, affected files, and test suggestions. Genuinely incomplete history returns **unknown** while still showing observed evidence. [Try the CLI, dashboard or MCP workflow](docs/preflight.md#historical-risk-analysis).

### Architecture overview

Inspect directed package and module dependencies, exact cycle presence, entry points, unresolved imports, and conservatively inferred layers from your saved scan. Run `agentmemory git architecture --json` (or `--package <dir>`), open **Git Intelligence → Architecture**, or call the read-only `git_architecture` MCP tool. Ambiguous, cyclic, and isolated modules stay `unclassified` instead of guessing from directory names. [Architecture guide](docs/git-architecture.md).

## Why did we remove Redis?

Imagine joining a project and asking your agent to add caching. It finds Redis in the Git log. Should it bring Redis back?

| What your agent can check | Evidence in this example |
| --- | --- |
| What changed? | One commit added Redis to the cache package. A later commit reverted that change. Both appear in the timeline below. |
| What does the project use today? | The scanned `pyproject.toml` no longer lists Redis. The cache module imports SQLite. |
| Why was Redis removed? | **Reason unknown.** The revert gives no explanation. |
| What should the agent remember? | You review the evidence and decide whether to save a decision, link an existing one or dismiss the finding. |

![AgentMemory scans a demo project, finds the Redis revert and records a reviewer’s decision to keep SQLite](docs/assets/git-intelligence.gif)

[Watch the 21-second MP4](docs/assets/git-intelligence.mp4) · [Reproduce the example in a temporary repo](docs/redis-walkthrough.md) · [Static timeline](docs/assets/redis-timeline.png)

**What happens a month later?** If someone changes a file attached to a decision, AgentMemory flags it as `needs_review` and withholds the old text from the agent. You can inspect the original in the dashboard and decide what still applies.

## What changed while your agent was away?

You saved a checkpoint before moving the catalog cache to SQLite. Three commits later, the original file is gone. Should the next agent recreate it?

In this sample project, open **Sessions**, select the latest checkpoint and expand **View changes**. You can see that `cache.py` moved to `services/catalog.py`. Two decisions cite files that changed. Review their evidence before resuming work.

| Since the checkpoint | Between two saved Git scans |
| --- | --- |
| ![Session summary with three commits, the cache rename and two decisions to review](docs/assets/rc3-session.png) | ![Changes tab showing the old module removed, a changed manifest, the new module and its test](docs/assets/rc3-changes.png) |

**Git Intelligence → Code map** shows the two exact renames and the commit behind each one. **Packages** shows which workspace members might need testing. RC3 reads npm, pnpm and uv workspace declarations.

<details>
<summary>See the rename history and the catalog’s dependencies</summary>

In **Git Intelligence → Changes**, compare two scans made with the same settings after different commits. Then open the current file in **Code map**. The newest move appears first. Follow both commits back to the original file.

![File history from cache.py through services/cache.py to services/catalog.py](docs/assets/rc3-history.png)

In **Packages**, select `catalog`. The left side shows which apps and packages use it. The right side shows its four direct dependencies. On small screens, use the lists below the package selector.

![Admin, mobile, web and checkout use catalog, which depends on pricing, cache, types and storage](docs/assets/rc3-packages.png)

</details>

[Try these workflows in the CLI](docs/git-history-intelligence.md#rc3-workflows) · [Request changes over MCP](docs/MCP.md#rc3-optional-git-context)

In [eight controlled questions](docs/git-context-benchmark.md), 2,048 bytes per answer kept all 12 scored facts. At 1,024 bytes three facts were missing, including two commit citations.

## Quick start

Use Python 3.12+, Git and [uv](https://docs.astral.sh/uv/). Run these commands in a Git project with at least one commit. You can try the dashboard without an agent account — follow the [disposable project walkthrough](docs/dashboard.md#walk-through-a-first-decision-in-a-disposable-project) for a non-Git demo, or use the [Redis walkthrough](docs/redis-walkthrough.md) for a Git-backed example.

```sh
uv tool install agentmemory-local==0.3.1
agentmemory doctor --mcp
agentmemory git scan --dry-run
agentmemory git scan --limit 200
agentmemory dashboard
```

Open **Git Intelligence → Timeline** and filter by **dependency**. An empty list is possible when no supported manifest changed in the scan window. Keep the dashboard URL private. Stop the server with **Ctrl+C**.

## Try Git Intelligence

The scan reads committed files at HEAD and up to 200 reachable commits by default. Observations stay in local SQLite. Each linked worktree has a separate scan. Run `agentmemory git findings --kind dependency` to inspect the evidence in your terminal. Use `agentmemory git scan --uncommitted` for a temporary preview of tracked edits and newly staged files.

To remove derived scans and review links across the project’s worktrees, run `agentmemory git clear` and confirm. Saved decisions remain.

Once you [connect an agent](#install), try this read-only prompt.

> Before editing the cache module, use git_overview and git_findings to check what changed. Cite the relevant files and commits. Tell me which decisions are confirmed and which questions are still open. Do not modify anything.

[How scans work and what they skip](docs/git-history-intelligence.md) · [Measured results on synthetic repositories](docs/git-discovery-benchmark.md)

## Why use it?

| When you… | AgentMemory helps you… |
| --- | --- |
| Switch agents or start a fresh chat | Resume a checkpoint with the objective, completed work, next steps, blockers and linked decisions. |
| Work on two branches at once | Share memory across linked Git worktrees. An independent clone gets separate memory, even on the same machine. |
| Find two answers to the same question | Compare conflicting values recorded under one decision key. Keep one and archive the alternatives without losing revisions. |
| Hit a familiar error | Search for the solution that worked in this project. |
| Need a smaller context | Limit the response size and inspect estimated savings from local usage counters. |

The CLI, dashboard and MCP server share a local SQLite database. You choose what to save. There is no background chat scraping, hosted memory service or required embedding API.

![AgentMemory — Local project memory for coding agents](docs/assets/banner.png)

## Install

For the latest stable version, run `uv tool install agentmemory-local`. The examples pin 0.3.1 for reproducibility.

**Python 3.12+ · Git · Windows, Linux and macOS**

[PyPI stable](https://pypi.org/project/agentmemory-local/0.3.1/) · [Release notes](https://github.com/emirhannavdar/AgentMemory/releases/tag/v0.3.1)

### Connect an agent

After the [quick start](#quick-start), run the following inside the target project. Replace `codex` with `claude`, `cursor`, or `vscode` for another client (add `--uvx` for `uvx` launch mode or `--dry-run` to preview).

```sh
agentmemory setup --client codex
agentmemory doctor --mcp
```

Restart the client and approve the server if prompted. Open **Agents** to inspect the worktree and database. `agentmemory-local` `0.3.1` exposes **16** local MCP tools (verify live with `agentmemory doctor --mcp`). Check the client separately by asking it to read a finding.

| Purpose | MCP tools |
| --- | --- |
| Review a project, architecture, or proposed edit | `git_onboarding`, `git_preflight`, `git_architecture`, `git_architecture_diff`, `git_diff_preflight`, `git_dependency_history` |
| Read a saved Git scan | `git_overview`, `git_findings`, `git_explain` |
| Remember decisions | `memory_store`, `memory_get`, `memory_search` |
| Reuse fixes | `error_store`, `error_search` |
| Hand off a session | `session_checkpoint`, `session_resume` |

[Tool arguments](docs/MCP.md#tool-arguments) · [Setup guide](docs/agent-setup.md) · [Troubleshooting](docs/diagnostics.md) · [Uninstall](docs/uninstall.md)

### Other install options

- **uvx** — Launch the MCP server directly with `uvx --no-config agentmemory-local==0.3.1 --worktree /absolute/path/to/your/git-worktree`.
- **pip** — Run `python -m pip install agentmemory-local==0.3.1` in a dedicated virtual environment. Keep the environment installed.
- **Upgrade from 0.3.0** — For a uv tool installation, run `uv tool install --upgrade agentmemory-local==0.3.1` and restart your client. Update any pinned `uvx` configuration to 0.3.1. No database migration or Git rescan is required.
- **Upgrade from 0.2.0 or an earlier release** — Back up your database, then run `uv tool install --upgrade agentmemory-local==0.3.1` if you used uv. Restart the client, check `agentmemory doctor --mcp`, and refresh older Git scans once (`FORMAT = 11`).
- **Agent-assisted source install** — Open your target project in a coding agent that can run local commands and send the prompt below. This installs the repository version, which may differ from the pinned package.

```text
Install AgentMemory in the current Git project from https://github.com/emirhannavdar/AgentMemory
```

### Supported agents

| Client | Setup option | Verified scope |
| --- | --- | --- |
| Codex | `--client codex` | 0.1.0 handoff verified across two live Windows sessions. Package checks passed on Windows, Linux and macOS. |
| Claude Code | `--client claude` | Configuration and stdio checked. Live sign-in test pending. |
| Cursor | `--client cursor` | Workspace configuration and stdio checked. Live editor test pending. |
| VS Code | `--client vscode` | `.vscode/mcp.json` (`servers.agentmemory`, `type: "stdio"`) and stdio checked. Live editor test pending. |

## Try a handoff

Use a disposable Git project with at least one commit. Replace `auth.py` with an existing, non-sensitive source file.

**First session**

> Use AgentMemory to save the decision “Cache permission checks per request” with auth.py as evidence. Create a checkpoint linked to that decision. The next step is to test cache invalidation. Give me the checkpoint ID.

**Fresh session in the same project**

> Use AgentMemory session_resume with checkpoint_id YOUR_CHECKPOINT_ID and include_changes set to true. Summarize committed changes, tell me which evidence to review and suggest the next step.

Change the evidence file and commit the edit in your disposable project. Try the same prompt again. Look for `needs_review` in the returned decision. The checkpoint still tells you what to do next. [MCP tools and context budgets](docs/MCP.md) · [Watch the Codex handoff](docs/assets/codex-handoff.mp4)

## Open the local dashboard

Run `agentmemory dashboard` in the target worktree. Keep the private browser link to yourself. Stop the server with **Ctrl+C**.

**Which agents share my decisions?** Choose **Quick start → View agents** or open **Agents** from the sidebar. Compare the active Git worktree and SQLite file with the local Codex, Claude Code and Cursor registrations. Switching accounts in your client leaves that local memory in place. [Separate work and personal memory](docs/agent-setup.md#separate-work-and-personal-memory) with different clones and database files.

**Dashboard examples.** The screenshots below use a sample project with simulated activity. Usage estimates vary by project.

![Dark overview showing a checkpoint, a decision linked to auth.py, usage estimates and health checks](docs/assets/dashboard.png)

Choose **Copy prompt** to take a checkpoint into a new session. Use **Ctrl+K** or **Cmd+K** to find a decision, session or saved fix.

![Recorded dashboard walkthrough showing the review filter, changed file evidence, checkpoint details and prompt copy](docs/assets/handoff.gif)

<details>
<summary>Light theme, health checks and local plugins</summary>

![Light dashboard overview](docs/assets/dashboard-light.png)

Filter **Memory Health** to inspect conflicting values, changed Git evidence and custom findings.

![Memory Health with Git evidence and a conflict expanded](docs/assets/memory-health.png)

Import a [TOML rule](examples/plugins/require-evidence.toml) to highlight missing evidence. Review it before enabling it.

![Local health rules and export templates](docs/assets/plugins.png)

</details>

### Review old decisions

Start with [archive suggestions](docs/dashboard.md#review-old-decisions). Revisions survive archiving. The [backup guide](docs/database-backup.md) explains how to restore a separate database. Scheduled backups run while the dashboard or MCP server is active.

### Export project decisions

Use **Decisions → Export** for Markdown or JSONL, or run `agentmemory export --format portable --output bundle.json` and `agentmemory import bundle.json --dry-run` for versioned SHA-256-checked bundles covering decisions and Error Memory. See [portable limits and JSON summaries](docs/database-backup.md#portable-v1-limits). Review the [export rules](docs/dashboard.md#export-project-decisions) before sharing the result.

## How it works

- **Storage** — SQLite with FTS5 for text search. Optional [semantic and hybrid search](docs/semantic-search.md) runs locally on CPU.
- **Retrieval** — MCP clients share project-scoped tools. [Git evidence and decision history](docs/decision-revisions.md) help you review older choices.
- **Privacy** — The agent can send retrieved content to its model provider. Secret filtering is best effort. Keep databases, backups, exports and dashboard links private. [Security policy](SECURITY.md)
- **Usage** — Estimates use four UTF-8 bytes per token for MCP response text. Actual token counts and billing depend on your model. [Measurement details](docs/MCP.md#usage-reports)

[Dashboard and CLI guide](docs/dashboard.md) · [Memory Health](docs/memory-health.md) · [Plugins](docs/plugins.md) · [Architecture and research](docs/README.md)

### Glama MCP listing

You can inspect AgentMemory's metadata, tool list, and quality score on [Glama MCP Servers](https://glama.ai/mcp/servers/emirhannavdar/AgentMemory). Because AgentMemory runs locally over `stdio` rather than as a hosted HTTP/SSE endpoint, try it locally with the [disposable first-decision walkthrough](docs/dashboard.md#walk-through-a-first-decision-in-a-disposable-project) or `uvx --no-config agentmemory-local==0.3.1 --worktree /path/to/repo`.

## Contribute

Pick a small change, check the discussion on the issue and follow the [fork-to-PR guide](CONTRIBUTING.md#first-contributions).

| Start with | Task |
| --- | --- |
| A benchmark runner | [#124 — Add reproducible synthetic latency, budget, and guardrail benchmark runner](https://github.com/emirhannavdar/AgentMemory/issues/124) |
| Multi-language discovery | [#132 — Add read-only Go (`go.mod`) and Rust (`Cargo.toml`) manifest dependency discovery](https://github.com/emirhannavdar/AgentMemory/issues/132) |

For a deeper Git challenge, add a test for a reused file name or a workspace with ambiguous package references. Check the [contribution map](CONTRIBUTING.md#contribution-map) for more options.

[Open unassigned starter issues](https://github.com/emirhannavdar/AgentMemory/issues?q=is%3Aissue%20is%3Aopen%20no%3Aassignee%20label%3A%22good%20first%20issue%22) · [Good first issues](https://github.com/emirhannavdar/AgentMemory/issues?q=is%3Aissue%20is%3Aopen%20label%3A%22good%20first%20issue%22) · [Help wanted](https://github.com/emirhannavdar/AgentMemory/issues?q=is%3Aissue%20is%3Aopen%20label%3A%22help%20wanted%22) · [Ask a question](https://github.com/emirhannavdar/AgentMemory/discussions/categories/q-a)

One useful contribution is a case where your agent **should have questioned an old decision**. Can you reproduce it with two small files and a checkpoint? Share the expected behavior, the actual result and your OS and client versions in a [sanitized issue](https://github.com/emirhannavdar/AgentMemory/issues/new). Never include private project data or credentials.

Other useful starting points include a live Claude Code or Cursor handoff report, a new [TOML plugin example](examples/plugins), or a regression test for worktree isolation. [Contribution guide](CONTRIBUTING.md) · [Roadmap](docs/ROADMAP.md)

To work on the source, run these commands from the AgentMemory checkout.

```sh
uv sync --locked --python 3.12
uv run pytest -q
uv run agentmemory dashboard --project demo
```

The named demo is separate from Git memory. Start without `--project` in a Git worktree to see MCP usage for that project.

[MIT license](LICENSE) · [Inter font license](src/agentmemory/dashboard/Inter-OFL.txt)
