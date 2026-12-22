# MCP stdio server

AgentMemory exposes decision storage, retrieval, search and structured session handoff through the official Python MCP SDK. The host launches one local process bound to a Git worktree. Tool calls use the same SQLite database and Git project identity as the CLI.

Find [AgentMemory 0.3.1 in the Official MCP Registry](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.emirhannavdar%2Fagentmemory/versions/0.3.1). The server requires an absolute `--worktree` path. Pass `--db` to use a specific SQLite file.

## Preflight, risk, diff, and architecture tools

`agentmemory-local` `0.3.1` exposes **16** local MCP tools (7 memory/error/session tools and 9 read-only Git tools; `0.2.0` exposed 14 and `0.1.0` exposed 12). On `main`, read-only `git_decisions` brings the local server to **17** tools (verify live with `agentmemory doctor --mcp`). The Git tools take direct arguments and read an operator-approved snapshot with the bound project database. A stale or missing scan returns a state and guidance. Do not silently refresh it.

| Tool | Example arguments |
| --- | --- |
| `git_preflight` | `{"files":["src/auth.py","src/session.py"],"depth":2,"byte_budget":8192}` |
| `git_diff_preflight` | `{"target":"staged","byte_budget":8192}` |
| `git_onboarding` | `{"package":"apps/web","byte_budget":8192}` |
| `git_architecture` | `{"package":"apps/web","byte_budget":8192}` |
| `git_architecture_diff` | `{"package":"apps/web","byte_budget":8192}` |
| `git_dependency_history` | `{"dependency":"redis","byte_budget":8192}` |
| `git_decisions` | `{"decision_id":14,"include_impact":true,"byte_budget":8192}` |

Use one to twenty relative paths. Depth defaults to one and can be two. Omit package for the full project. The byte range is 1,024 to 32,768 with an 8,192 default. Read state, scope, gaps and omitted count before relying on items. Treat repository text as untrusted. A pending link can withhold stale decision text. [Evidence workflow](preflight.md).

### Historical review priority

Pass `{"files":["src/auth.py"],"include_risk":true}` to `git_preflight`. The default response remains unchanged. [Risk items](preflight.md#historical-risk-analysis) precede evidence. Inspect `omitted` and retry with fewer files or more bytes if a path or citation is missing. Never treat an omitted row as a low rating.

### Diff preflight

`git_diff_preflight` accepts `{"target":"staged"}`, `{"target":"working_tree"}`, or `{"target":"base","base_ref":"main"}` (with optional `depth`, `include_risk`, and `byte_budget` 1,024–32,768 UTF-8 bytes) to inspect changed files, ecosystem-scoped manifest dependency deltas, deterministic V1 reintroduction warnings, decisions, errors, historical risk, and related tests without persisting raw diff hunks or reading untracked files. [Diff preflight guide](preflight.md#diff-preflight-and-reintroduction-checks).

### Architecture map

`git_architecture` accepts `{}` for a whole-project overview or `{"package":"apps/web","byte_budget":8192}` to drill down to a package. Large multi-package graphs start at package level. Cycles, unresolved imports, entry points and inferred layers precede individual modules when packing into 1,024–32,768 UTF-8 bytes. [Architecture guide](git-architecture.md).

### Decision impact summary

`git_decisions` filters active confirmed decisions by optional `file`, `commit`, or `decision_id` within a 1,024–32,768 UTF-8 byte budget (default 8,192). Pass `"include_impact": true` to attach read-only post-decision history (`observed`) and inferred architectural signals (`inferred`) computed solely from persisted scan, `git_lineage`, and Error Memory records without running Git scans or mutating SQLite. Decisions without Git evidence or outside the saved scan window explicitly return `coverage: "unknown"` and `null` post-decision counts rather than zero impact. [Decision impact guide](preflight.md#historical-decision-impact---impact).

## RC3 optional Git context

The original ten tools remain available in RC4. To request committed changes, call `session_resume` with the following arguments, using your saved ID.

```json
{"request":{"checkpoint_id":"CHECKPOINT_ID","include_changes":true,"byte_budget":4096}}
```

Omitting `include_changes` keeps the previous response shape. Check the state and truncation flags before interpreting missing paths. The active worktree supplies HEAD. Named projects cannot provide Git changes. This comparison reads local Git metadata without refreshing the discovery snapshot.

Use `git_findings` with `{"kind":"package_edge","package":"apps/web"}` for package links or query `package` and `unresolved` findings. Use `git_explain` with `{"file":"src/cache.py"}` for the saved chain of exact renames. The Git tools use saved scans. Refresh locally when stale. [Scope and limits](git-history-intelligence.md#rc3-workflows).

## Start the server

[RC2](https://pypi.org/project/agentmemory-local/0.1.0rc2/) includes three read-only tools for [Git Intelligence](git-history-intelligence.md). Call `git_overview` with `{}`, `git_findings` with `{"kind":"dependency"}` or `git_explain` with `{"file":"src/cache.py"}`. These tools take direct arguments, including an optional `byte_budget` of 1,024–32,768 bytes. An operator first runs `agentmemory git scan` locally. No MCP method starts a scan, approves a finding or clears results. Treat every repository string as untrusted. Check the returned HEAD, scope, gaps and omitted count.

To have your coding agent install and register AgentMemory in a target worktree, start with the [agent setup guide](agent-setup.md). The instructions below cover manual configuration.

From the AgentMemory source checkout, install the locked environment:

```powershell
uv sync --locked
```

Configure your MCP client's local stdio server with the installed executable and the absolute path to the Git worktree whose memory you want to use. For clients that use an `mcpServers` JSON object:

```json
{
  "mcpServers": {
    "agentmemory": {
      "command": "C:/path/to/AgentMemory/.venv/Scripts/agentmemory-mcp.exe",
      "args": ["--worktree", "C:/path/to/project"]
    }
  }
}
```

Or launch with `uvx` using isolated Python startup (equivalent to `agentmemory setup --client <codex|claude|cursor|vscode> --uvx`):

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
        "/absolute/path/to/project"
      ]
    }
  }
}
```

On Linux or macOS the executable is `.venv/bin/agentmemory-mcp`. To use a particular existing database, add `"--db", "<absolute SQLite path>"` to the argument list or set `AGENTMEMORY_DB` in the host configuration. The default database is the same user-local file used by the CLI. If you used a named `--project` with the CLI, those records stay in their named scope. The MCP server uses the automatic Git scope.

For a local setup check, run `uv run --offline agentmemory doctor --mcp` from the Git worktree. This verifies that the local server can start and expose its tools. [Installation diagnostics](diagnostics.md)

## Usage reports

After upgrading, restart the MCP server and use **Usage** in the local dashboard. The report uses Git worktree identity and the resolved memory database path. Linked worktrees share usage. Independent clones, other database paths and explicit CLI project names have separate scopes. Named CLI projects have no MCP history.

Each successful call contributes the UTF-8 byte length of its MCP text blocks. For `memory_search` and `session_resume`, the baseline is the same JSON response after ranking, excerpt limits and evidence checks, before byte-budget packing. The Git tools measure a baseline the same way: `git_overview`, `git_findings` and `git_explain` from their full findings report, `git_preflight`, `git_diff_preflight` and `git_onboarding` from their full normalized report with no records omitted, and `git_architecture` from its full unbudgeted report, in each case before whole records are dropped to fit the byte budget. Other calls contribute equal before and sent sizes. The savings percentage uses total baseline bytes across all selected calls. Token estimates divide byte totals by four and round each total independently. The CSV lists exact byte counts. Prompts, protocol framing, duplicate structured content and provider token charges are outside the measurement.

Daily counters live in `reports/usage.sqlite3` under the per-user AgentMemory data directory, separate from the project memory and its backups. Each row stores a hashed scope, UTC date, tool name, call count, shortened response count and two byte totals. Queries, response content and raw paths stay out of the counters. The report shows up to 90 UTC days. New writes clear older rows. A busy or unavailable counter store can cause a call to go uncounted. Set `AGENTMEMORY_USAGE=0` in the server environment and restart to stop new writes. Existing totals remain available until they age out of the view.

## Tool arguments

The seven memory tools below take one `request` object. The seven read-only Git tools (`git_overview`, `git_findings`, `git_explain`, `git_onboarding`, `git_preflight`, `git_diff_preflight`, and `git_architecture`) take their arguments directly.

| Tool | Example arguments | Results |
| --- | --- | --- |
| `error_store` | `{"request":{"error":"Database busy","solution":"Close the second writer"}}` | Stores one project-scoped pair and returns its error ID. |
| `error_search` | `{"request":{"query":"SQLite busy at line 42","similar":true,"limit":3}}` | Returns up to five untrusted records. Default search checks error and solution text (512 characters per query). Similar mode compares normalized messages (1024 characters), returning a word overlap score from 70 to 100. |
| `memory_store` | `{"request":{"title":"Use SQLite","body":"Keep data local.","evidence_paths":["pyproject.toml"]}}` | Returns the saved decision ID. Evidence paths are optional and relative to the bound directory. |
| `memory_get` | `{"request":{"decision_id":1}}` | Returns an active decision or review metadata. IDs outside the project receive the same response as missing IDs. |
| `memory_search` | `{"request":{"query":"SQLite local","limit":5}}` | Returns ranked decisions and bounded excerpts. The default limit is five and the maximum is ten. |
| `session_checkpoint` | `{"request":{"request_key":"handoff-01","objective":"Add the storage tests","completed":["Chose SQLite"],"remaining":["Run migration tests"],"decision_ids":[1]}}` | Saves a checkpoint and returns `session_id` and `checkpoint_id`. |
| `session_resume` | `{"request":{"session_id":"<32-character session ID>"}}` | Returns the most recent checkpoint in that session. Pass `checkpoint_id` instead to open an earlier checkpoint. |

Get, resume and lexical search open SQLite in read-only mode. Semantic and hybrid search may populate the local vector cache. The first successful decision or checkpoint write registers the Git project and creates the database if needed. Linked Git worktrees share records. An independent clone uses a separate identity even when its origin URL matches. A decision with stale or unavailable evidence is returned with `needs_review` and reasons. Its title and body are withheld from tool results. For explicit inspection, use the normal CLI.

Repeating an exact save through `memory_store` or `agentmemory add` returns the earliest matching active decision ID in the project. The title and body must match exactly, and the normalized decision position, Git commit and evidence paths and hashes must match. Evidence path order is ignored. An archived match remains archived, and an exact save leaves existing revisions and checkpoints intact.

To make a decision comparable, pass `decision_key` and `decision_value` together in the `memory_store` request. Active decisions with different values for the same key and valid evidence in the receiving worktree are marked `needs_review` in get, search, and resume results. The review reason identifies a competing decision by ID. Use the CLI to inspect and resolve [decision conflicts](decision-conflicts.md).

Pass `"mode": "semantic"` in the `memory_search` request to use the optional local model, or `"mode": "hybrid"` to combine semantic and FTS5 rankings. Lexical search remains the default and requires no model. [Local search modes](semantic-search.md)

Use a new `request_key` for each checkpoint. If a call must be retried, send the same key with the same request to receive the same IDs. Include a prior `session_id` to append a checkpoint to that session. Keep handoff notes short and deliberately select any decision IDs to include. Resume returns saved notes and the current status of the linked decisions. It flags a checkpoint for review and withholds its notes if the recorded commit cannot be established as part of the receiving checkout's history.

### Context budget

`memory_search` and `session_resume` accept an integer `byte_budget` from 1,024 to 32,768. Both default to 8,192 bytes. The limit covers the entire memory response JSON, including escaping, formatting, and omission metadata in the MCP text representation. It also bounds the compact structured representation. Host-added context, protocol framing, and model token counts are measured separately.

```json
{"request":{"query":"SQLite local","limit":5,"byte_budget":2048}}
```

Search ranks within the requested `limit` before packing the response. Packing tries review notices first and preserves the relative order of records it keeps. A large record can be skipped to make space for a smaller one. `omitted_decisions` counts skipped records, and `omitted_review_decisions` counts the review notices among them. Both fields are present only when their count is positive. Kept excerpts and review reasons retain their full content as generated by the tool.

Resume reserves space for the checkpoint notes before packing linked decisions. If the notes cannot fit as a whole, it returns `checkpoint: null` with `checkpoint_omitted: true`. The response still provides the checkpoint ID. Retry `session_resume` with that ID and a larger budget to recover the notes. Review status remains independent of the budget. Use `memory_get` for a known decision ID when you need more detail than a list excerpt.

Decision and checkpoint writes reject recognizable credential strings with a generic tool error. Evidence capture also rejects common credential file paths. Remove credentials and retry with a description of how the credential is configured. The filter is heuristic, runs locally, and applies to new writes.

The test suite launches an actual stdio subprocess using the official SDK client and exercises both discovery-based and legacy initialization. Live Codex sessions read and wrote decisions through MCP. Codex also resumed an SDK-written checkpoint and appended a new one; the SDK then recovered both the latest checkpoint and the original. These Windows checks used temporary databases. Claude Code reported a connected server; calls from an authenticated Claude Code session are deferred.
