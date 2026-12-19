# Roadmap

## Current stable track (`0.3.1`)

- **Previous stable releases:** `0.1.0` (local SQLite/FTS5 memory, checkpoints, Memory Health, TOML plugins, Git Intelligence, 12 stdio MCP tools — [PROJECT_STATUS.md](PROJECT_STATUS.md#stable-release-010)) and `0.2.0` (Historical Risk, Git Architecture, Git Diff Preflight + V1 reintroduction checks, CLI byte budgets, Official MCP Registry, 14 stdio MCP tools — [PROJECT_STATUS.md](PROJECT_STATUS.md#stable-release-020)).
- **Included in `0.3.1` (`16` MCP tools, snapshot `FORMAT = 11`):**
  - Opt-in declarative TOML [Decision Guardrails](plugins.md#decision-guardrails) for manifest dependencies and static architecture boundaries across Health, Preflight, Diff Preflight, MCP, and Dashboard (#90, #129).
  - Worktree-scoped VS Code MCP setup (`agentmemory setup --client vscode`, `.vscode/mcp.json`) alongside Codex, Claude Code, and Cursor (#131).
  - Read-only [local branch history preview](git-history-intelligence.md#preview-history-unique-to-other-local-branches-source-checkout) (`agentmemory git branches [--only-diverged]`) outside `HEAD` (#78, #128).
  - Versioned [portable memory export & import](database-backup.md#portable-memory-export-and-import) (`export --format portable`, `import --dry-run`) with SHA-256 integrity checks, secret re-filtering, and transactional rollback (#91).
  - Privacy-safe `agentmemory doctor --json` (#144), read-only `agentmemory cleanup --report [--json]` (#123), `plugin list/validate --json` (#127), Dashboard Memory health **Copy CLI command** button (#130), Dashboard `Ctrl+K` command palette 60-result overflow refinement hint (#33), and ~20x faster Windows single-project backup staging (#94).
  - Static JS/TS relative imports (#67), npm dependency groups (#43), HEAD vs historical scan coverage breakdowns (`FORMAT = 11`, #44), dependency timelines (`git_dependency_history`, #88), saved architecture comparisons (`git_architecture_diff`, #89), interactive graph selection (#93), `uvx` setup (#92), and [Python CLI names and aliases](git-history-intelligence.md#discover-python-cli-commands-source-checkout) (#42).
- **[Shipped in 0.3.1](PROJECT_STATUS.md#stable-release-031)** — JSON export summaries (#145, PR #157), consistent portable v1 validation and mutually exclusive export options.
- **Planned / in-progress directions (no promised release date):**
  - Collect reproducible reports on `0.3.1` setup, guardrails, missing evidence, and stale decisions; prioritize data loss, cross-project leakage, and incorrect evidence over feature requests.
  - Evaluate Go/Rust manifest discovery (#132), historical decision impact views (#121), preflight `--explain` payloads (#122), reproducible synthetic benchmarks (#124), and live Claude Code / Cursor / VS Code handoffs.

## Open contribution tracks

| Area | Next outcome |
| --- | --- |
| Ecosystem coverage | Add read-only Go (`go.mod`) and Rust (`Cargo.toml`) manifest dependency discovery ([#132](https://github.com/emirhannavdar/AgentMemory/issues/132)). |
| Decision intelligence | Add read-only historical decision impact summary ([#121](https://github.com/emirhannavdar/AgentMemory/issues/121)). |
| Explainability | Add optional `--explain` ranking and budget breakdown to CLI preflight ([#122](https://github.com/emirhannavdar/AgentMemory/issues/122)). |
| Benchmarks | Add reproducible synthetic latency, budget, and guardrail benchmark runner ([#124](https://github.com/emirhannavdar/AgentMemory/issues/124)). |

Find [open unassigned starter issues](https://github.com/emirhannavdar/AgentMemory/issues?q=is%3Aissue%20is%3Aopen%20no%3Aassignee%20label%3A%22good%20first%20issue%22), browse all [open contribution tasks](https://github.com/emirhannavdar/AgentMemory/issues), or [propose a workflow](https://github.com/emirhannavdar/AgentMemory/discussions/categories/ideas). These are directions for contributors, without a promised release date.

## Earlier preview milestones

Git discovery shipped in [RC2](https://pypi.org/project/agentmemory-local/0.1.0rc2/). RC3 adds workspace maps, exact rename chains, scan comparisons and checkpoint changes. Extend the [budget benchmark](git-context-benchmark.md) to larger mixed-language histories and check the [stable criteria](stable-release-checklist.md). Keep scan consent local. [Implementation and limitations](git-history-intelligence.md)

RC2 includes [health reports](memory-health.md), [TOML plugins](plugins.md), error management, project preferences and scheduled backups. See the release evidence and outstanding client checks in the [preview checklist](preview-release.md). The original planning milestones below provide historical context.

Planning baseline 2026-12-11. Delivery and performance targets are proposals. The core has a zero mandatory infrastructure budget.

## Phase 0 — Research and Design

- **Objective:** Select a problem and design the minimum approach that can test it.
- **Deliverables:** Competitor and market matrix, name screening, standards research, benchmark protocol, architecture, ADRs and a scoped MVP.
- **Dependencies:** Public sources, developer maintainer feedback and access to selected host versions for later comparisons.
- **Acceptance:** All documents linked and internally consistent; product hypotheses, evidence limits and open decisions visible.
- **Risks:** Existing tools cover the proposed workflow, or sampled issues overstate demand.
- **Checklist:** [x] Source and design documentation prepared. [ ] Maintainer decision. [ ] Live competitor fixture and product positioning validation.

## Phase 1 — Memory Core

- **Objective:** Deliver a reliable local CLI for one developer.
- **Deliverables:** uv/Python packaging, scoped SQLite and FTS5, CRUD, revision CAS, bounded evidence checks, secret controls and test fixtures.
- **Dependencies:** Approval of Phase 0 and relevant ADRs, FTS5 on distributions and named Python/Git baselines.
- **Acceptance:** One CLI writes, reads and updates fixture decisions with correct eligibility. Two processes preserve data under retries and contention. Recovery and deletion verified.
- **Risks:** Path binding, permissions, FTS tokenization and SQLite busy behavior.
- **Checklist:** [x] Scaffold and schema. [x] Implement scoped CLI. [x] Verify backup and purge locally on Windows and Ubuntu under WSL. [ ] Verify hosted CI on Windows, Linux, and macOS.

## Phase 2 — Agent Integration

- **Objective:** Demonstrate cross-agent handoff from two fresh sessions.
- **Deliverables:** Five stdio tools, versioned schemas, manual host configuration, local smoke tests, checkpoint/resume and optional skill trial.
- **Dependencies:** Phase 1, supported SDK and real Claude Code/Codex builds.
- **Acceptance:** A receiving host resumes the correct checkpoint with withheld stale decisions explained, under budget and without project leaks.
- **Risks:** Host versions, plugin settings, startup failures and low voluntary checkpoint use.
- **Checklist:** [x] Windows SDK interoperability and live Codex handoff. [x] Local configuration and diagnostics guide. [ ] Authenticated Claude Code handoff. [ ] A/B compare against a manual note.

## Phase 3 — Intelligent and Reliable Memory

- **Objective:** Improve retrieval and review with measured evidence.
- **Deliverables:** Cross-lineage conflict review, search ranking and deduplication. Local hybrid search uses optional CPU embeddings and a SQLite vector cache. A vector extension remains an option for larger corpora.
- **Dependencies:** Benchmark fixture, representative queries and evidence quality labels.
- **Acceptance:** Review actions remain deterministic, no degradation of isolation or eligibility, measured value before committing a model dependency.
- **Risks:** False conflicts, reindex cost, cross-platform model packaging and budget growth.
- **Checklist:** [x] Implement conflict review, optional semantic and hybrid search, and vector caching. [x] Compare search modes on the synthetic retrieval fixture. [ ] Verify retrieval quality on independent and larger datasets. [ ] Measure context and token budgets. [ ] Evaluate deduplication.

## Phase 4 — Open Source Release

- **Objective:** Release a documented and supportable package under the repository's MIT license.
- **Deliverables:** Confirmed package name, English README and CONTRIBUTING, PyPI/GitHub distribution, demo GIF/video, CI, security and release checklist.
- **Dependencies:** Supported host matrix, fixture evidence, maintainer-approved name and authenticated release path.
- **Acceptance:** Clean installation from declared channels, three-platform checks, public reproduction steps, privacy notes and verified clean release artifacts.
- **Risks:** Naming conflicts, packaging errors, accidental sensitive example data, unsupported performance claims.
- **Checklist:** [ ] Approve public positioning. [ ] Verify publishing names. [ ] Validate artifacts and docs. [ ] Publish only with maintainer authorization.

## Phase 5 — Ecosystem and Growth

- **Objective:** Increase successful use and meaningful contributions with an affordable maintenance surface.
- **Deliverables:** Validate Cursor/Grok Build and other client versions, compatibility guides, contributor fixtures and published token/latency results. Evaluate local dashboard and extension API on demand.
- **Dependencies:** Usage feedback, confirmed privacy boundaries and ownership capacity.
- **Acceptance:** Additional hosts pass the same tool and scope cases. New capabilities have measured demand and documentation owners.
- **Risks:** Adapter churn, maintainer workload and broader capture/exposure.
- **Checklist:** [ ] Interview adopters. [ ] Validate additional clients. [ ] Publish benchmarks. [ ] Prioritize any dashboard or plugin proposal using evidence.
