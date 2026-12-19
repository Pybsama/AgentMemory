# Project status

Updated **2026-12-19**. Current stable PyPI & Official MCP Registry release **0.3.1** (`16` MCP tools, snapshot `FORMAT = 11`). Phase 2 host validation continues.

## Stable release 0.3.1

[PyPI](https://pypi.org/project/agentmemory-local/0.3.1/) · [Release and checksums](https://github.com/emirhannavdar/AgentMemory/releases/tag/v0.3.1) · [TestPyPI](https://test.pypi.org/project/agentmemory-local/0.3.1/) · [Official MCP Registry](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.emirhannavdar%2Fagentmemory/versions/0.3.1)

Portable exports validate the reader's limits before writing. Scripts can use [JSON export summaries](database-backup.md#export-summaries-031) to check counts and integrity. Upgrading from 0.3.0 keeps portable v1, the database schema, all 16 MCP tools and Git snapshot format 11 unchanged.

- [Release validation](https://github.com/emirhannavdar/AgentMemory/actions/runs/50467565095) for [4591381](https://github.com/emirhannavdar/AgentMemory/commit/4591381ccf27caf465444559abea4f59450d5ad6) passed on Ubuntu, Windows and macOS. Each platform reported 363 passed and 21 skipped in the core suite and verified isolated setup, wheel and source installs.
- [TestPyPI](https://github.com/emirhannavdar/AgentMemory/actions/runs/50468645685) and [PyPI](https://github.com/emirhannavdar/AgentMemory/actions/runs/50468945757) published the same files as the GitHub release. A fresh PyPI install on Windows 11 with Python 3.12.15 passed CLI, doctor, Dashboard asset, plugin, Git, MCP search and checkpoint/resume checks.
- [Registry validation](https://github.com/emirhannavdar/AgentMemory/actions/runs/50469300855) and [publication](https://github.com/emirhannavdar/AgentMemory/actions/runs/50469348560) succeeded. Both the versioned and latest Registry records returned `io.github.emirhannavdar/agentmemory@0.3.1` with `agentmemory-local` over stdio.

```text
48879d4653567a6b61f263849efec804dc9f5c1d7a91b1c138ad468390ef6fa0  agentmemory_local-0.3.1-py3-none-any.whl
b6cb15ff8fd920ad5223481742223427a286c241de7d101aedf6ac15a47e2b64  agentmemory_local-0.3.1.tar.gz
```

## Stable release 0.3.0

[PyPI](https://pypi.org/project/agentmemory-local/0.3.0/) · [Release and checksums](https://github.com/emirhannavdar/AgentMemory/releases/tag/v0.3.0) · [TestPyPI](https://test.pypi.org/project/agentmemory-local/0.3.0/) · [Official MCP Registry](https://registry.modelcontextprotocol.io/v0/servers?search=io.github.emirhannavdar%2Fagentmemory) · [Announcement](https://github.com/emirhannavdar/AgentMemory/discussions/149)

Commit `1577cfc3ecb45d96d8d063e60174e545421f793c` passed [Windows, Linux and macOS release validation](https://github.com/emirhannavdar/AgentMemory/actions/runs/50313345097) and [4-platform CI including Ubuntu Chromium](https://github.com/emirhannavdar/AgentMemory/actions/runs/50313333497). Downloads from [TestPyPI](https://github.com/emirhannavdar/AgentMemory/actions/runs/50316353668), GitHub Releases, and [PyPI](https://github.com/emirhannavdar/AgentMemory/actions/runs/50316721859) matched these exact SHA-256 digests:

```text
87684376abf8079f03d75904ecc626dc8409cfb16d54c9ea258694d2eaa1fb09  agentmemory_local-0.3.0-py3-none-any.whl
65587af6d63767e0ff53bf49bea0ef61c3a4fbbe11b0ef00d77bdccdfb0d137c  agentmemory_local-0.3.0.tar.gz
```

After verifying the live PyPI ownership marker (`<!-- mcp-name: io.github.emirhannavdar/agentmemory -->`), [Publish MCP Registry](https://github.com/emirhannavdar/AgentMemory/actions/runs/50317191816) published `io.github.emirhannavdar/agentmemory@0.3.0` to `registry.modelcontextprotocol.io` via GitHub OIDC. Includes everything validated in `0.3.0rc1` plus two community PRs merged cleanly on `main`:

- **Dashboard Memory health Copy CLI command (#130, PR #142 by `@exitliqllm`)** — Copies literal `agentmemory health --json` with accessible clipboard fallback and mobile/theme regressions.
- **Privacy-safe `agentmemory doctor --json` (#144, PR #147 by `@k48561276-a11y`)** — Structured `ok` + ordered `checks` output with local path/exception redaction and exit-code preservation across `--db`, `--semantic`, and `--mcp`.

Community contributors shipped in `v0.3.0`: `@abubokkor-cse` (PR #119, PR #120), `@k48561276-a11y` (PR #135, PR #137, PR #140, PR #147), and `@exitliqllm` (PR #138, PR #142).

## Release candidate 0.3.0rc1

[PyPI](https://pypi.org/project/agentmemory-local/0.3.0rc1/) · [Pre-release and checksums](https://github.com/emirhannavdar/AgentMemory/releases/tag/v0.3.0rc1) · [TestPyPI](https://test.pypi.org/project/agentmemory-local/0.3.0rc1/) · [Announcement](https://github.com/emirhannavdar/AgentMemory/discussions/143)

Commit `3bfd342f9e52ff0bb12b26bd8debf22d7b0604c9` passed [Windows, Linux and macOS release validation](https://github.com/emirhannavdar/AgentMemory/actions/runs/50292826895) and [4-platform CI including Ubuntu Chromium](https://github.com/emirhannavdar/AgentMemory/actions/runs/50292815007). Downloads from [TestPyPI](https://github.com/emirhannavdar/AgentMemory/actions/runs/50298605684), GitHub Pre-releases, and [PyPI](https://github.com/emirhannavdar/AgentMemory/actions/runs/50299007912) matched these exact SHA-256 digests:

```text
c5e1371906f1351a130b3c3921956e8df20e29b246b61241984330070305b483  agentmemory_local-0.3.0rc1-py3-none-any.whl
404cf76045ec82317a972c993599a917f50efd212f0ae225d8c90e7c9b733f64  agentmemory_local-0.3.0rc1.tar.gz
```

`0.3.0rc1` exposes all **16** local MCP tools and snapshot `FORMAT = 11`. Refresh older saved Git scans once with `agentmemory git scan` after upgrading; saved decisions, Error Memory, checkpoints, and backups remain untouched. Post-`0.3.0rc1` on `main`: Dashboard Memory health now includes a read-only **Copy CLI command** button (`agentmemory health --json`, #130 / PR #142 by `@exitliqllm`).

Community contributors included in `0.3.0rc1`: `@abubokkor-cse` (PR #119, PR #120), `@k48561276-a11y` (PR #135, PR #137, PR #140), and `@exitliqllm` (PR #138).

- **VS Code MCP Setup (#131)** — Worktree-scoped `agentmemory setup --client vscode` (`.vscode/mcp.json` using `servers.agentmemory`, `type: "stdio"`, `--uvx`, `--dry-run`) and Dashboard **Agents** detection.
- **Decision Guardrails (#90, #129)** — Opt-in declarative TOML dependency and boundary guardrails evaluated across `health`, `git preflight`, `git preflight --staged/--working-tree/--base`, MCP, and Dashboard, with ready-to-validate community examples.
- **Local Branch History Preview (#78, #128)** — Bounded, read-only `agentmemory git branches` (and `--only-diverged`) preview of commits unique to other local `refs/heads/*` branches outside `HEAD`.
- **Portable Memory Export & Import (#91)** — Versioned `schema_version = 1` bundle (`export --format portable`, `import --dry-run`) with decisions + Error Memory, SHA-256 integrity checks, secret filtering, and transactional rollback.
- **Dependency, Architecture & Coverage Upgrades (#42, #43, #44, #67, #88, #89, #92, #93, #118, #127, #33, #29)** — `git_dependency_history`, `git_architecture_diff`, JS/TS relative imports, npm dependency groups, HEAD vs historical scan coverage breakdowns, `setup --uvx`, `plugin list/validate --json`, Dashboard palette 60-result overflow hint, SQLite usage counter write-concurrency hardening, and `glama.json`.

## Stable release 0.2.0

[PyPI](https://pypi.org/project/agentmemory-local/0.2.0/) · [Release and checksums](https://github.com/emirhannavdar/AgentMemory/releases/tag/v0.2.0) · [TestPyPI](https://test.pypi.org/project/agentmemory-local/0.2.0/) · [Official MCP Registry](https://registry.modelcontextprotocol.io/v0/servers?search=io.github.emirhannavdar%2Fagentmemory) · [Announcement](https://github.com/emirhannavdar/AgentMemory/discussions/114)

Commit `e7930ba53b4d4d87f0d7ae4bac6754c5ec58f87c` passed [Windows, Linux and macOS release validation](https://github.com/emirhannavdar/AgentMemory/actions/runs/50044058586) and [4-platform CI including Ubuntu Chromium](https://github.com/emirhannavdar/AgentMemory/actions/runs/50039637719). Downloads from [TestPyPI](https://github.com/emirhannavdar/AgentMemory/actions/runs/50046958995), GitHub Releases, and [PyPI](https://github.com/emirhannavdar/AgentMemory/actions/runs/50047244330) matched these exact SHA-256 digests:

```text
d122d98bdaef34cec4201ed8ca7c3226fecbf1a061d0a1e4d99a092e48858284  agentmemory_local-0.2.0-py3-none-any.whl
54d4396319019ae138a3d990f41c3e3dbcdc713b0c7d7d57773b4010d2da28d3  agentmemory_local-0.2.0.tar.gz
```

After verifying the live PyPI ownership marker (`<!-- mcp-name: io.github.emirhannavdar/agentmemory -->`), [Publish MCP Registry](https://github.com/emirhannavdar/AgentMemory/actions/runs/50047526127) published `io.github.emirhannavdar/agentmemory` `0.2.0` to `registry.modelcontextprotocol.io` via GitHub OIDC. An isolated `uvx --no-config` launch against the published `0.2.0` wheel in a disposable Git repository verified MCP `initialize` + `tools/list` returning all **14 tools** over protocol `2026-07-28`. Live authenticated Claude Code and Cursor handoffs remain open for community verification.

- **Historical risk analysis (#64, #68)** — Read-only file-level review priority (`git risk`, dashboard and opt-in `git_preflight(include_risk=true)`), keeping genuinely incomplete scan coverage explicit as `unknown` while separating unrelated repository-wide exclusions from file-level lineage coverage.
- **Git Architecture** — Shared read-only package, module, cycle, entry point, unresolved import and topology-based layer analysis via `git architecture`, `git_architecture` MCP tool, and **Git Intelligence → Architecture**. See [Git Architecture](git-architecture.md) and [ADR 0013](decisions/0013-git-architecture.md).
- **Git Diff Preflight & V1 Reintroduction Checks (#86, #87)** — Read-only `git preflight --staged/--working-tree/--base` and `git_diff_preflight` MCP tool (14 MCP tools total in `0.2.0`; verify live with `agentmemory doctor --mcp`), with strict UTF-8 byte-budget enforcement across manifest issues, single-snapshot consistency, and `packaging.requirements` dependency parsing (`FORMAT = 7`). See [Diff preflight guide](preflight.md#diff-preflight-and-reintroduction-checks).
- **Official MCP Registry (#66)** — Exposes `agentmemory-local` console script alongside `agentmemory` and `agentmemory-mcp`, validated `2025-12-11` `server.json`, live PyPI ownership marker, and manual GitHub OIDC publishing workflow.

## Stable release 0.1.0

[PyPI](https://pypi.org/project/agentmemory-local/0.1.0/) · [Release and checksums](https://github.com/emirhannavdar/AgentMemory/releases/tag/v0.1.0) · [TestPyPI](https://test.pypi.org/project/agentmemory-local/0.1.0/)

Commit `ee509133af99b8adecbe0f5374186f289d454290` passed [Windows, Linux and macOS validation](https://github.com/emirhannavdar/AgentMemory/actions/runs/49791169042). Each platform ran 205 core tests and skipped ten optional tests. All 215 passed locally with Chromium and the local embedding model. Both distributions passed fresh installs. Downloads from [TestPyPI](https://github.com/emirhannavdar/AgentMemory/actions/runs/49793234798), GitHub and [PyPI](https://github.com/emirhannavdar/AgentMemory/actions/runs/49793581924) matched these SHA-256 digests.

```text
87d7a78346e90f0d506ca06df3ba3293e74605d06b0e4198b656fe5b5f7da8a5  agentmemory_local-0.1.0-py3-none-any.whl
de5a749c5eec260c5d45966210c7a73249c9fc6287632a551e2b28152fe7b206  agentmemory_local-0.1.0.tar.gz
```

On Windows the validated wheel recovered RC4 decisions, revisions, search results and a checkpoint from both an upgraded database and an independent restore. Two live Codex sessions shared the decision, next step and error solution. A separate host probe checked changed evidence and clone isolation. Live Claude Code and Cursor handoffs remain unverified.

A clean PyPI installation using uv passed. A direct pip attempt encountered a transfer error while resolving dependencies. In another environment pip installed 0.1.0 with dependencies preinstalled by uv. Both passed pip check, doctor with twelve tools and Git preflight.

## 0.1.0 preparation

The [RC4 announcement](https://github.com/emirhannavdar/AgentMemory/discussions/61) had no independent reports at review. Open issues covered improvements and test coverage. The previous Windows backup failure passed after [refreshing CI](https://github.com/emirhannavdar/AgentMemory/pull/25). Dependabot alerts are enabled. The runtime audit found no known vulnerabilities across 50 packages on December 16, 2026.

The credential filter now handles password-only Redis URLs and driver-qualified database URLs. It cannot identify every credential or remove secrets already stored. Use synthetic data when reporting problems. The new recovery test checks the legacy search rebuild, revision history, a linked checkpoint, automatic backup and project isolation.

On Windows, `python -m benchmarks.git_discovery` measured the last 200 commits of a synthetic 10,000-commit history in 1.373 s cold and 0.574 s cached. One more commit took 1.077 s. The 1,000-commit window took 2.182 s and peaked at 2.20 MiB of traced Python allocations. This single-file fixture excludes Git child process memory and does not measure large working trees.

## RC4 release

[GitHub pre-release](https://github.com/emirhannavdar/AgentMemory/releases/tag/v0.1.0rc4) · [TestPyPI](https://test.pypi.org/project/agentmemory-local/0.1.0rc4/) · [PyPI](https://pypi.org/project/agentmemory-local/0.1.0rc4/)

Commit `df7dadd0b588e6ba3dcc8f0bd0c028e180047869` passed [validation on Windows, Linux and macOS](https://github.com/emirhannavdar/AgentMemory/actions/runs/49771661507). [TestPyPI](https://github.com/emirhannavdar/AgentMemory/actions/runs/49778730290) and [PyPI](https://github.com/emirhannavdar/AgentMemory/actions/runs/49779063022) verified both distributions in clean environments. The downloaded wheel and source hashes matched the [release manifest](https://github.com/emirhannavdar/AgentMemory/releases/download/v0.1.0rc4/SHA256SUMS) across both indexes and GitHub.

Two live Codex sessions on Windows used the validated wheel. The first called onboarding and saved a decision, error and checkpoint. The second recovered the decision, next step and solution, then matched the decision to the intended file with preflight. Separate MCP checks confirmed stale evidence protection and independent clone isolation. A clean Windows PyPI install passed doctor with twelve tools and a current preflight report. Live Claude Code and Cursor handoffs remain unverified.

## RC4 local verification

Windows 11 and Python 3.12.15 passed the isolated Codex setup and repeatability checks. The wheel and source distribution each passed a clean CLI and MCP probe with twelve tools, including the two read-only reports. An RC3 database retained a saved decision after refresh and the earlier backup restored independently. The local dependency audit reported no known vulnerabilities in 50 runtime packages.

## RC4 features

[Preflight and onboarding](preflight.md) add two read-only MCP tools. CLI and Dashboard share the same reports. [Architecture](decisions/0012-preflight.md) · [Benchmark](preflight-benchmark.md) · [Release checklist](rc4-checklist.md). Hosted checks and live client verification remain separate.

## RC3 release

[Published RC3](https://pypi.org/project/agentmemory-local/0.1.0rc3/) includes [checkpoint changes, scan comparisons, exact renames and workspaces](git-history-intelligence.md#rc3-workflows). Review [context measurements](git-context-benchmark.md), then follow the [release runbook](publishing.md). Hosted validation, a live client handoff and publication are separate milestones. [Stable criteria](stable-release-checklist.md).

## Completed

- **RC2 launch** — [Announcement](https://github.com/emirhannavdar/AgentMemory/discussions/52), [walkthrough](redis-walkthrough.md) and [contribution map](../CONTRIBUTING.md#contribution-map). The local demo uses the published package and a disposable project. The [launch kit](launch.md) contains drafts for external communities.

- **Git History Intelligence ([published RC2](preview-release.md#published-rc2))** adds opt-in discovery, worktree-specific maps, human review and three read-only MCP tools. [Scope and measured limitations](git-history-intelligence.md) and [architecture](decisions/0011-git-discovery.md). RC1 predates this feature. The temporary preview reads newly staged files from the index, even after further edits.

- Prepared the 0.1.0rc1 distribution and manual [release pipeline](publishing.md). The local Windows Codex handoff used the recorded checkpoint ID and recovered a decision, solution and next action in a fresh authenticated session. An ID-free resume was rejected. Claude Code and Cursor require login for live validation.

- Added shared read-only memory health checks, CLI JSON, dashboard review links, local version 2 plugin management and three example plugins. [Health benchmark](memory-health.md) and [plugin guide](plugins.md).

- Added project settings for archive suggestions, opt-in startup archiving, dashboard filtering and sorting, query privacy, local MCP counters and the existing backup schedule. Preferences use optimistic concurrency checks. A missing or unreadable policy never triggers automatic archiving on its own.

- Added [automatic project backups](database-backup.md#automatic-project-backups) with persisted opt-in intervals, shared dashboard and MCP scheduling, retry and seven-copy retention. Tested concurrent checks, missed runs, recovery, project isolation and manual backup preservation.

- Added project-scoped Error Memory edits and confirmed permanent deletion in the dashboard and CLI. Dashboard writes check the original pair. Project backups retain the highest deleted error ID to prevent reuse. MCP tools continue to support recording and search.

- Added [archive suggestions](../README.md#review-old-decisions), a read-only cleanup preview and opt-in transactional archiving. Project snapshots preserve the last write time. No age is inferred for older records. Tested rollback, project isolation, checkpoint protection and the dashboard review flow.

- Inspected the Desktop AgentMemory repository, root README, MIT LICENSE and baseline Git status. At start, main tracked origin/main. Existing untracked .idea/ content was outside the documentation scope.
- Inspected 25 competitor/adjacent repositories including the 16 requested URLs, and researched issue signals, name collisions and current MCP and Agent Skills material.
- Drafted the English design, benchmark protocol, proposed scope, ten ADRs, roadmap and linked documentation index.
- Implemented SQLite-backed decision creation, retrieval, revision history and archiving, with project-scoped CLI commands.
- Added FTS5 search for decision titles and bodies. Older databases are backfilled on first use, and SQLite triggers keep the index in sync. Search only returns active decisions in the selected project.
- Added automatic Git project identity to the CLI. Linked worktrees share one project ID and independent clones have separate IDs, including clones of the same origin.
- Added Git and file evidence for decisions, with read-time review reasons and evidence preserved in revision history.
- Added a local [MCP stdio server](MCP.md) for decision storage, retrieval and search in a startup-bound Git worktree. The official SDK client is exercised over stdio in both protocol modes.
- Verified live Codex decision transfer in both directions with the local MCP SDK client. The CLI also read and searched a decision stored by Codex. The Windows integration checks used temporary databases.
- Added project-scoped session checkpoints and resume to [MCP stdio](MCP.md). Checkpoint retries reuse the original IDs, and resume reports incompatible Git history and stale linked decisions. A live Codex session resumed an SDK-written checkpoint and appended a new one that the SDK then recovered.
- Added an [MCP context budget](MCP.md#context-budget) for decision search and session resume. A bounded response keeps complete records, prioritizes review notices within the decision list, and reports omitted decisions and checkpoint notes.
- Measured [handoff response size and fact retention](research/handoff-budget-benchmark.md) at ten budgets. On the invoice export fixture, 3.25 KiB retained the checkpoint and both critical decisions, saving 617 response bytes and 131 tokens in each of two local encodings. The default 8 KiB returned the full fixture.
- Added local pre-write credential checks for decisions, edits, checkpoint notes and evidence paths. CLI and stdio tests use synthetic credentials and check that rejected values stay out of responses, logs and the database.
- Added project-scoped CLI purge with explicit confirmation. It removes the decision, history, evidence and search entries in one transaction. Checkpoint links to removed decisions report them as unavailable.
- Added [SQLite backup and restore commands](database-backup.md) for the entire shared database. They verify SQLite integrity and foreign keys before publishing a new file. A temporary WAL-mode database test covers decisions, history, evidence, search and checkpoint data.
- Added [archived decision search and reactivation](decision-revisions.md#archive-and-reactivate-a-decision). The CLI can find and reactivate a scoped decision while preserving its ID, revisions and evidence.
- Added [decision conflict review](decision-conflicts.md) for different values under a shared key. Detection uses current decisions in the same project and evaluates Git and file evidence for the receiving checkout. CLI search and MCP reads flag conflicts and withhold conflicting decision content.
- Added [exact save deduplication](MCP.md#tool-arguments) to CLI and MCP. A repeated save reuses an active ID within the same project when text, Git evidence and normalized decision position match. Older duplicates retain their IDs and history.
- Added [optional local semantic search](semantic-search.md) to the CLI and MCP using quantized multilingual E5 on CPU. Search ranks the selected project's decision texts with cosine similarity. The real-model fixture compares English and Turkish queries against the default FTS5 search.
- Added [hybrid search](semantic-search.md#hybrid-search) to the CLI and MCP. Reciprocal Rank Fusion combines the FTS5 and offline semantic rankings, deduplicates decisions and retains the project, archive, evidence and conflict checks.
- Split CLI command groups and MCP tool handlers into internal modules. The existing CLI and MCP entry points, command output and tool schemas were checked against the pre-refactor behavior.
- Added a [local SQLite vector cache](semantic-search.md#sqlite-vector-cache) for semantic and hybrid search. Text edits invalidate vectors in the same transaction, purge removes them and a later search computes missing vectors.
- Added a [reproducible MCP retrieval benchmark](research/retrieval-benchmark.md) for lexical, semantic and hybrid search. It measures labeled retrieval, abstention, isolation and empty versus populated vector-cache latency.
- Added [relevance checks for semantic and hybrid search](semantic-search.md#when-no-candidate-qualifies). Weak semantic candidates are dropped before fusion, and identifier queries require a whole match in the requested scope.
- Measured lexical, semantic and hybrid search on [28 independent benchmark queries](research/retrieval-benchmark.md#independent-queries-and-record-counts), including English and Turkish paraphrases, unrelated prompts and scope controls. The benchmark can pad a project with deterministic synthetic decisions for scale checks.
- Added a [separate relevance tuning fixture](research/retrieval-benchmark.md#tuning-queries) for testing score changes before independent evaluation. Kept the current relevance rules after an experimental filter reduced recall on the tuning set.
- Reduced [vector scoring cost](research/retrieval-benchmark.md#vector-scoring-cost) with Python 3.12's dot product. The tuning and independent fixtures returned identical rankings before and after the change.
- Reduced [first-query time with an empty vector cache](research/retrieval-benchmark.md#empty-vector-cache-startup) by using up to three ONNX Runtime threads. Windows comparisons at 1,000 and 10,000 records preserved ordered results and review statuses while reducing first-query latency by 18–29% in semantic and hybrid modes.
- Added [local installation diagnostics](diagnostics.md) for SQLite/FTS5, Git and optional CPU inference and MCP stdio health checks. The checks do not create a project database or change its records.
- Added [agent-assisted setup](agent-setup.md) from the repository link. Setup checks the local runtime, registers MCP in the target worktree and verifies the saved entry. It preserves existing registrations and leaves client trust settings to the user.
- Added [cross-platform CI and a clean Codex setup check](ci.md). The core suite and clean setup passed locally on Windows and Ubuntu under WSL. The manually triggered Linux job's real-model test commands also passed under WSL.
- Prepared the [Codex source preview checklist](preview-release.md), [contributor guide](../CONTRIBUTING.md), and [removal guide](uninstall.md). The wheel and source archive both passed clean Windows installs, SQLite read/write, and MCP diagnostics. A locked dependency audit reported no known vulnerabilities in its results.
- Added an [App Server handoff check](preview-release.md#verify-handoff-without-model-usage). From a clean Windows Python environment, a fresh Codex process recovered a decision and checkpoint. Changed evidence hid the stale body, and a separately cloned project could not read, search or resume the original memory. The check uses direct MCP calls without starting model turns.

To search an existing database:

```powershell
uv run agentmemory search --db .\cli-demo.sqlite3 --project project-a --query "SQLite" --limit 5
```

Search matches all supplied words and orders matches by FTS5 relevance. The first search of an older database needs write access to build the index. Subsequent searches open the database read-only.

## Git project memory

From inside a Git worktree, omit `--project` to select the repository automatically:

```powershell
uv run agentmemory add --title "Use SQLite" --body "Store decisions locally."
uv run agentmemory search --query "SQLite"
```

Run the second command from any linked worktree using the same installed CLI and database. On Windows the default database is under Local AppData, on macOS under Application Support, and on Linux under XDG_DATA_HOME or ~/.local/share. Use `--db` or `AGENTMEMORY_DB` to choose an existing database, using the same absolute path from each worktree.

The registry associates an opaque project ID with the canonical shared Git directory and its filesystem identity. The first `add` for a Git project creates that association. Reads and failed lookups leave the registry unchanged. Moving the shared Git directory changes the binding. Existing named records remain available through their original `--project` and database path; outside Git use an explicit project name. The `git:` prefix is reserved for automatically resolved IDs.

## Decision evidence

```powershell
uv run agentmemory add --title "Use SQLite" --body "Store decisions locally." --evidence pyproject.toml
uv run agentmemory get --id 1
uv run agentmemory search --query "SQLite"
```

Repeat `--evidence` for up to eight worktree files. Paths are relative to the command's working directory and stored relative to the repository root. Each source must be a regular file of at most 4 MiB. AgentMemory records the current Git commit and the SHA-256 digest of each source's working-tree bytes, including uncommitted changes. It keeps paths and digests in the database and leaves the file contents on disk.

If a source changes, disappears or cannot be checked, or if the recorded commit cannot be verified as an ancestor of the current commit, `get` flags the decision for review and still shows its contents for inspection. `search` shows the decision ID and review reason for those matches. Evidence verification describes the observed checkout; source bytes and commits cannot establish the correctness of a decision by themselves.

An `update` without `--evidence` keeps the current evidence. After reviewing a change, pass `--evidence` with all relevant paths to replace the current evidence. The prior revision retains its original commit and sources. Existing decisions without evidence retain their previous behavior.

## Pending and gates

- **Release artifacts:** The [isolated MCP candidate](preview-release.md#isolated-mcp-release-candidate) from `3ea03f3` passed clean wheel and source installs on Windows 11, Ubuntu/WSL2 and macOS. The Linux and macOS builds reproduced both digests. Windows also verified that exact pair.
- **Codex source preview:** The [authenticated Windows check](preview-release.md#authenticated-windows-preview-attempt) recovered a decision and checkpoint in a fresh session. A later [Windows approval-flow check](preview-release.md#windows-setup-with-command-approval) verified a sandboxed `doctor --mcp` and Codex registration after command-level approval. A bare link elicited a clarification.
- **Host and platform validation:** Hosted core and clean setup checks passed on Windows, Linux and macOS. Codex read, wrote and resumed memory in Windows tests. Claude Code reported a connected MCP server. Authenticated Claude Code decision and checkpoint calls are deferred. [Hosted CI run](https://github.com/emirhannavdar/AgentMemory/actions/runs/49265449781)
- **Retrieval validation:** Improve rejection of unrelated queries in semantic and hybrid search using a separate tuning set. Measure whether reducing first-query vector-cache population time helps on representative projects. Extend handoff measurements to other workflows and host-reported tokens, and measure precision of the 70% word-overlap threshold on real projects.
- **Published RC2:** Both distributions passed three-platform checks. The [release record](preview-release.md#published-rc2) separates package verification from authenticated agent sessions.

- **Local dashboard:** The [dashboard command](../README.md#open-the-local-dashboard) serves one project on loopback with a per-launch access token. Title and body edits use the storage revision guard and preserve previous versions. Search runs on the loaded snapshot. Refresh to recheck evidence and reload sessions.
- **Project recall:** CLI, dashboard and MCP share explicit error/solution pairs. Recent checkpoint references adjust search rank, and the dashboard and CLI suggest similar decisions using word overlap. The dashboard checks candidate revisions before archiving conflicting alternatives in one transaction.
- **Cursor:** Windows setup created the ignored workspace registration. An SDK client launched its configured command, listed seven tools on the earlier build and recovered a synthetic solution. Live editor handoff remains pending.
- **Local exports:** The [export command](../README.md#export-project-decisions) writes project-scoped Markdown, JSONL or a versioned TOML template. It shares the CLI search review rules, checks for secrets and publishes complete files without overwriting existing destinations. Templates are data-only and require an explicit path.
- **Error similarity and dashboard downloads:** CLI, MCP and dashboard support normalized error comparison with numeric code matching. The browser downloads Markdown and JSONL snapshots of eligible decisions through the local authenticated API. Templates stay CLI-only.
- **Project storage:** The [storage panel](database-backup.md#one-project-from-the-dashboard) reports project payload sizes and creates single-project SQLite backups. Restore creates a separate file. A two-project WAL fixture verified project isolation, revision history, Git evidence, positions, archived decisions, checkpoints, error memory, cached embeddings and FTS5 search.
- **Dashboard usage reports:** Local daily counters cover all ten MCP tools. [Usage reports](MCP.md#usage-reports) show measured response bytes, estimated tokens, tool totals and a CSV breakdown. A synthetic search on Windows dropped from 3,658 to 776 bytes at a 1,024-byte budget. The dashboard and CSV agreed on 2,882 bytes saved.
- **Ecosystem and product validation:** Additional hosts, user interviews, competitor comparisons and further plugin types remain pending.
- **Research limitations:** Public GitHub API rate limits left some contributor, commit and release fields unknown.

## Original planning decisions

- **Existing or accepted baseline:** repository is currently named AgentMemory and contains an MIT LICENSE. User-set objectives include local data and zero mandatory infrastructure spend.
- **Proposed:** local modular monolith, Python/SQLite/FTS5, one private store per user with project-bound access, stdio MCP and the five-tool minimum, explicit writes and immutable revisions, and conservative Git/file evidence validation. See the [ADR index](README.md#architecture-decision-records).
- **Accepted ADRs:** none.

## Known risks and open questions

File changes can trigger unnecessary reviews. Processes with the same filesystem permissions can access the database. Synthetic benchmarks cannot establish token savings on real client sessions. Cross-client behavior still needs independent field reports.

## Next recommended actions

Collect reproducible reports from the [Redis walkthrough](redis-walkthrough.md). Test Claude Code and Cursor when credentials are available. Use the same synthetic fixtures for any future product comparisons.
