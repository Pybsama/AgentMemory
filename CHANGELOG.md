# Changelog

## Unreleased

## [v0.3.1](https://github.com/emirhannavdar/AgentMemory/releases/tag/v0.3.1) - 2026-12-19

- Add a privacy-safe `agentmemory export --json` summary for scripts, including portable bundle counts and digest (#145, PR #157 by `@k48561276-a11y`).
- Check portable v1 record counts, text fields, decision positions and final UTF-8 size before publishing a file. Invalid exports fail without overwriting the destination or dropping records to fit.
- Reject conflicting export options before reading memory. Report malformed portable digests and invalid nested JSON as validation errors.

## v0.3.0

Stable release expanding AgentMemory to **16 MCP tools** (`git_architecture_diff` and `git_dependency_history` added alongside the 14 tools from `0.2.0`), **Decision Guardrails**, **VS Code MCP setup (`.vscode/mcp.json`)**, **Portable Memory Export & Import**, **Local Branch History Preview**, and snapshot format **`FORMAT = 11`**. Run `agentmemory git scan` once after upgrading from `0.2.0` to refresh saved Git snapshots; saved decisions, Error Memory, checkpoints, and backups are preserved.

Includes everything shipped in `v0.3.0rc1` plus two community improvements:

- Add privacy-safe `--json` output to `agentmemory doctor` (`ok` boolean + ordered `checks` with local path/exception redaction and exit-code preservation across `--db`, `--semantic`, and `--mcp`) (#144, PR #147 by `@k48561276-a11y`).
- Add **Copy CLI command** button to the Dashboard **Memory health** toolbar copying literal `agentmemory health --json` with accessible clipboard fallback (#130, PR #142 by `@exitliqllm`).

Thanks to external contributors `@abubokkor-cse` (#119, #120), `@k48561276-a11y` (#135, #137, #140, #147), and `@exitliqllm` (#138, #142)!

## v0.3.0rc1

Pre-release candidate expanding AgentMemory to **16 MCP tools** (`git_architecture_diff` and `git_dependency_history` added alongside the 14 tools from `0.2.0`) and snapshot format **`FORMAT = 11`**. Run `agentmemory git scan` once after upgrading from `0.2.0` to refresh saved Git snapshots; saved decisions, Error Memory, checkpoints, and backups are preserved.

Thanks to external contributors `@abubokkor-cse` (#119, #120), `@k48561276-a11y` (#135, #137, #140), and `@exitliqllm` (#138)!

- Add read-only, project-scoped maintenance summary report (`agentmemory cleanup --report [--json]`) grouping unverifiable evidence, conflicts, similar pairs, and archive candidates by ID without mutating storage (#123, PR #140 by `@k48561276-a11y`).
- Add `--client vscode` setup support (`agentmemory setup --client vscode`, `--uvx`, `--dry-run`) for worktree-scoped `.vscode/mcp.json` (`servers.agentmemory`, `type: "stdio"`) and Dashboard **Agents** status detection (#131).
- Add opt-in, deterministic TOML **Decision Guardrails** (`type = "guardrail"`, `kind = "dependency"` and `kind = "boundary"`, outcomes `info` / `review_required` / `violation`, explicit `unknown` fallback on missing/stale/incomplete coverage) evaluated across `agentmemory health`, `git preflight`, `git preflight --staged/--working-tree/--base`, MCP `git_preflight` / `git_diff_preflight`, and the local Dashboard, with example plugins in `examples/plugins/` including `require-decision-key.toml` and `guardrail-no-momentjs.toml` (#90, #129 PR #138 by `@exitliqllm`).
- Add read-only **Local Branch History Preview** (`agentmemory git branches`, plus `--only-diverged` filter) inspecting commits unique to other local `refs/heads/*` branches outside `HEAD` with cross-branch deduplication, `outside_head` provenance labeling, strict privacy path filtering, truncation/shallow awareness, and zero database or Git state mutations (#78, #128 PR #137 by `@k48561276-a11y`).
- Add **Portable Memory Export & Import** (`agentmemory export --format portable` and `agentmemory import`) with `schema_version = 1`, decisions + Error Memory support, canonical SHA-256 integrity verification (corruption detection, not authorship), secret re-filtering, zero-mutation `--dry-run`, explicit confirmation, single-transaction SQLite rollback, duplicate skipping, conflict reporting, and cross-project/clone isolation while preserving legacy `jsonl`/`markdown` exports (#91).
- Add machine-readable `--json` output to `agentmemory plugin list` and `agentmemory plugin validate` (with path redaction and unhashable guardrail `outcome` validation fix) (#127, PR #135 by `@k48561276-a11y`).
- Add an accessible, non-focusable 60-result overflow refinement hint (`role="status"`) to the Dashboard `Ctrl+K` command palette when 61+ items match, stopping scan on overflow while preserving keyboard navigation, themes, and mobile layout (#33).
- Expose npm declaration groups (`dependencies`, `devDependencies`, `peerDependencies`, `optionalDependencies`) derived on the fly in manifest findings alongside multi-group membership tracking (`old_groups`/`new_groups`), add persistent non-overlapping HEAD vs historical scan coverage breakdowns (`coverage` and `history_coverage`, `FORMAT = 11`), and add a cross-platform disposable named-project walkthrough (#43 PR #119 by `@abubokkor-cse`, #44 PR #126, #29 PR #120 by `@abubokkor-cse`).
- Fix intermittent Windows CI timeout in `test_schedule_http_boundary_and_damaged_policy` by building unpublished single-project backup staging files in memory-journal mode with a single `os.fsync()` prior to atomic `os.link()` publication (cutting `copy_project()` latency ~20x on Windows) (#94).
- Add Python CLI command and alias discovery (`[project.scripts]`) in manifest findings (#42), static JS/TS relative imports (#67), chronological dependency history (`git dependency-history` / `git_dependency_history`, #88), saved architecture diff (`git architecture --compare` / `git_architecture_diff`, #89), interactive dashboard architecture graph focus (#93), `uvx` setup mode (`agentmemory setup --uvx`, #92), SQLite usage counter write-concurrency hardening (#118), and Glama MCP directory ownership metadata (`glama.json`).

## v0.2.0

- Expose the `agentmemory-local` console entry point alongside `agentmemory` and `agentmemory-mcp`, align `server.json` with the official `2025-12-11` MCP Registry schema (`--no-config`, mandatory `--worktree`, optional `--db`), include the PyPI ownership marker in `docs/PYPI.md`, and add a manual GitHub OIDC MCP Registry publishing workflow.
- Enforce strict UTF-8 byte-budget limits across `git_diff_preflight` (including independent `manifest_issues` budgeting, `omitted_manifest_issues` tracking, and deterministic minimal-envelope protection) and enforce a single validated snapshot identity (`HEAD`, checkout, worktree slot, scan signature) across live diff, saved findings, and lineage reads.
- Replace ad-hoc dependency regexes with `packaging.requirements` for Python (`Requirement(raw.strip())` + PEP 503 canonicalization) and bounded segment-level validation for Python and scoped npm packages, reporting `filtered_dependencies` explicitly instead of silently dropping dependencies (`FORMAT = 7`).
- Preserve all original coverage `gaps` in `git_overview`/`git_findings`/`git_explain` MCP summaries whenever the full response fits inside the requested UTF-8 byte budget, compacting `gaps` only when required and exposing `gaps_truncated` / `omitted_gaps` separately from finding `omitted` counts.
- Validate long dotted Python imports safely per component (`<= 64` chars/segment, `<= 320` chars total, `<= 32` segments) while tracking `rejected_imports` / `rejected_relative_imports` without storing rejected names (`FORMAT = 6`), and expose persistent snapshot `coverage` alongside per-run `metrics` across cold, warm, delta, and legacy scans.
- Harden Git Diff Preflight with ecosystem- and manifest-scoped dependency identity (PEP 503 for Python, scoped npm semantics for JS), explicit privacy-safe manifest analysis failure reporting (`diff_coverage`), accurate `detected`/`eligible`/`inspected`/`excluded`/`truncated` diff counts, reverted-blob confidence separation (`verified_revert`, `declared_revert`, `inferred_inverse`, `cross_path`, empty-blob filtering), and safe working-tree SHA-1/SHA-256 / CRLF / Git-filter checks.
- Add read-only Git Diff Preflight (`agentmemory git preflight --staged/--working-tree/--base` and `git_diff_preflight` MCP tool, 14 tools total on `main`) with deterministic V1 reintroduction detection for removed dependencies, exact reverted blobs, and deleted files (#86, #87).
- Separate file-level historical risk coverage from unrelated repository-wide non-history exclusions (such as binary assets or excluded files elsewhere in the tree), exposing `coverage` (`complete`, `file_complete`, `incomplete`) and `coverage_reason` consistently across CLI, MCP, and Dashboard (#68).
- Distinguish incomplete dependency graph coverage (`Unknown / Incomplete` cycle status, `isolation_status: "unknown"`, and conservative layer withholding in packages with truncated/unparsed Python imports) from verified complete packages, pack `git_explain` lineage budgets in exact O(L + N) UTF-8 bytes without fixed reserves, and separate `fully_inspected`, `partially_inspected`, and `skipped` scan metrics.
- Report Python import parser truncation counts and coverage gaps explicitly instead of silently dropping imports past the 60-item or byte limit (`FORMAT = 5`). Refresh existing Git scans once to pick up the updated parser format.
- Pack `git_overview`, `git_findings`, and `git_explain` MCP summaries with exact O(N) incremental UTF-8 byte accounting across omitted digit boundaries and small trailing records.
- Resolve Python relative imports in Git Architecture from their importing package. Refresh existing Git scans once to pick up the new parser facts.
- Add read-only Git Architecture analysis (`git architecture`, `git_architecture` MCP tool and **Git Intelligence → Architecture** dashboard tab) covering Python modules, Python/JS/TS workspace packages, directed cycles, entry points, unresolved links and topology-based layer inference.
- Add read-only historical risk analysis via `git risk`, the dashboard and opt-in `git_preflight` reports. Unknown coverage stays explicit.

## v0.1.0

- Ship local SQLite project memory, Git evidence, preflight reports, session handoffs and the local dashboard.
- Block credentials in password-only Redis URLs and database URLs with driver suffixes before saving records.
- Exercise legacy search rebuilds and automatic project backups with revisions and checkpoints across recovery.
- Back up before upgrading. Review existing records separately because the filter only checks new writes.

## v0.1.0rc4

- Add read-only preflight and onboarding reports over MCP, CLI and the local dashboard.
- Link decisions to commits and errors, retain prior revision links and flag carried links for review.
- Inspect two levels of potential impact, co-changes, hotspots, possible inversions and test hints.
- Refresh existing discovery caches once. Review the migration and backup steps before upgrading.

## v0.1.0rc3

- Show committed changes since a checkpoint in the dashboard, CLI and opt-in MCP resume.
- Compare consecutive compatible Git scans and trace chains of exact file renames.
- Map npm, pnpm and uv workspace members and local dependency hints.
- Add a reproducible Git context benchmark and separate RC and stable publication gates.
- Refresh existing Git scans once for the new cache format. Saved decisions remain available.

## v0.1.0rc2

- Preview newly staged files with `git scan --uncommitted` before committing, even when the working copy has changed again.
- Discover existing projects with a consent-based scan of committed source and Git history. Trace additions, removals and reversions, check file activity and inspect likely test relationships.
- Review evidence in the CLI or dashboard. Save reviewed decisions, link existing records, record verified fixes or dismiss candidates.
- Retrieve bounded Git evidence through three read-only MCP tools. Existing search and resume continue to use saved memory.
- Use Quick start and Agents to check local client registrations and verify the installed MCP server.

See the [Git Intelligence guide](docs/git-history-intelligence.md) for limits, review semantics and removal instructions.

## v0.1.0rc1

First Codex release candidate. The package version is 0.1.0rc1.

- Share decisions, revision history, Git evidence, checkpoints and error solutions across local coding sessions through seven MCP tools.
- Search with SQLite FTS5 or optional local semantic and hybrid retrieval. Review response bytes and estimated token savings.
- Review conflicts, archive suggestions, storage, preferences and automatic project backups in a local browser.
- Run read-only memory health checks in the dashboard and CLI. Use JSON for automation.
- Import version 2 TOML templates and custom health rules. Version 1 export templates remain available by explicit path.

### Upgrade and recovery

Back up the shared database before upgrading. Restart the dashboard and MCP servers after updating the checkout and running `uv sync --locked`. Existing decisions with unknown ages stay outside automatic archiving. New schedules, startup archiving and installed plugins require explicit activation. Restore to a new file before switching clients.

### Preview limitations

Live Codex handoff evidence covers earlier Windows checks. Track authenticated agent tests, hosted platform validation and publication separately in the release report.
