# Review a change before editing

RC4 adds two read-only MCP tools and local review controls. In a Git worktree, run `agentmemory git scan --dry-run` and review the intended scope. Then run `agentmemory git scan --limit 200`. For an existing RC3 scan use `agentmemory git refresh` to rebuild the cache under the same settings. A new scan format resets the previous comparison baseline. Run another scan after a commit to compare again.

## Diff preflight and reintroduction checks

Included in `0.2.0` and later. Inspect staged index changes, tracked working-tree changes, or committed changes against a local base revision without persisting raw diff hunks or executing repository code:

```sh
agentmemory git preflight --staged --json
agentmemory git preflight --working-tree --json
agentmemory git preflight --base main --byte-budget 8192 --json
```

For MCP, call read-only `git_diff_preflight` with `{"target":"staged","byte_budget":8192}` (or `"working_tree"` / `"base"` with `base_ref`). Diff preflight disables external diff helpers and textconv filters, ignores untracked files by default, caps inspection to 20 changed files, and never runs `git fetch`, `git checkout`, or an implicit scan.

When a saved scan is available, deterministic V1 reintroduction detection checks three observed signals:

- **Dependency reintroduction:** a manifest (`pyproject.toml` or `package.json`) adds a dependency previously removed in scanned history.
- **Exact reverted blob restoration:** a changed file's Git blob hash matches a blob previously reverted or inverted.
- **Previously deleted file restoration:** a newly added file path matches a file deleted in an earlier scanned commit.

Every reintroduction item cites the historical commit SHA, any linked decision or error IDs, and an explicit limitation noting that a historical removal or revert explains *what* changed rather than *why*. Removed configuration-key and function-level similarity checks are outside V1.

## Use Decision Guardrails in hooks or CI

```sh
agentmemory git preflight --staged --fail-on-violation
agentmemory health --json --fail-on-violation
```

By default, a guardrail violation does not change the exit code. With `--fail-on-violation`, both commands print the usual report, then exit `3` if any guardrail reports `violation`. This works with `--file`, `--staged`, `--working-tree` and `--base`. Preflight checks the findings before applying `--byte-budget`, so a violation can block the hook even if the report omits it. Rerun without the budget to see all findings.

`review_required`, `info`, `pass` and `unknown` do not trigger exit `3`. An `unknown` result means coverage was insufficient, not that the check passed. Runtime errors and critical health failures still exit `1`; usage errors exit `2`.

## Explaining priority tiers and budget omissions

Pass `--explain` to `agentmemory git preflight` (with `--file`, `--staged`, `--working-tree`, or `--base`, and optionally `--byte-budget` and `--json`) to inspect item priority tiers and count-only omission boundaries:

```sh
agentmemory git preflight --file auth.py --explain --json
agentmemory git preflight --staged --byte-budget 1024 --explain --json
```

Default CLI and MCP preflight responses remain unchanged when `--explain` is omitted. When enabled:

- Each returned item includes `explain` with its integer `priority_tier` (lower values rank first), `reason`, and any tier driver (`guardrail_outcome`, `risk_level`, or `review_status`).
- The top-level `explanation` object summarizes `budget_bytes`, `included_count`, `omitted_count`, `included_tier_range`, `omission_boundary_tier`, count-only `omitted_by_reason` and `omitted_by_kind`, and policy/cap counts (`excluded_by_policy_count`, `truncated_files_count`) when present.
- `--byte-budget` counts the serialized UTF-8 payload including explanations. Explanation metadata never includes excluded paths, omitted identifiers, or withheld decision details.

## Historical risk analysis

Included in `0.2.0` and later. Run these commands in the target repository, replacing the checkout and file paths. Use the same `--db` for both commands if you use a custom database.

```sh
agentmemory git scan --limit 200
agentmemory git risk --file auth.py --file api.py --depth 2 --json
agentmemory git risk --file auth.py --file api.py --depth 2 --byte-budget 1024 --json
```

In **Git Intelligence → Pre-change Review**, select up to 20 files and choose **Review changes**. For MCP, request `git_preflight` with `{"files":["auth.py"],"include_risk":true}`. CLI `git risk` is unbudgeted by default; pass `--byte-budget` (1,024 to 32,768 UTF-8 bytes) to reproduce MCP record selection and omission counts for the same files and depth (the budget caps the serialized report payload, separate from terminal formatting). Reading a report never starts a scan. The results describe the saved history, not the consequences of a proposed diff.

### How to read a rating

Each distinct path gets a `risk` item. A level is a review heuristic, not a probability or a release gate. Count each of these signals once per file.

- At least one decision needs review. Check its current evidence before relying on it.
- A previous error links to the path or to an available decision for it.
- An explicit revert or a possible exact reversal occurred. Inspect both commits to understand intent.
- At least two distinct commits were classified as fixes using conventional commit subjects.
- At least ten distinct commits touched the file in the scan.

| Level | Interpretation |
| --- | --- |
| High | A decision needs review or at least two signal types apply. |
| Medium | One signal applies and no decision needs review. |
| Low | No signals were observed in the available complete history. Check suggested tests anyway. |
| Unknown | Coverage is insufficient. This takes precedence over every other level. Review any visible signals manually. |

For example, one possible reversal and a linked error yield high priority even if the file changed just three times. A healthy decision alone adds no risk. Follow the supporting commit, decision and error records. Inspect potential dependents and suggested tests across the selected files. Tests are never executed by this report.

A stale, missing, quick or filtered scan cannot establish low risk. Neither can an absent file, a binary/unreadable target file, fewer than two observed commits, or a history chain that ends before file creation (such as shallow history, scan window limits, merges, excluded changes in the file's lineage, truncated >500-file commits, or hitting the 25,000-finding cap). Unrelated repository-wide source exclusions (for example a binary PNG asset or excluded `.env` file elsewhere in the tree that did not affect the queried file's linear commit chain) no longer force a complete file's rating to `unknown`; such ratings set `coverage: "file_complete"` with an explicit `coverage_reason`. Refresh the saved scan after HEAD changes. Increase the window where appropriate. Exact renames are followed back to creation. Reusing a path does not transfer earlier change counts. Counts exclude dismissed findings and duplicate reversal evidence for the same commit. The report uses local data only. Agent responses can reach your configured model.

## A catalog migration

A teammate moved the catalog module twice. The old manifest cited by a decision changed. Before editing, open **Git Intelligence → Pre-change Review**, enter a path, press Enter to add it, and choose **Review changes**. Repeat for up to 20 repo-relative file arguments. An absent path may still have history or a containing workspace. A missing result is never a guarantee of safety.

![Catalog migration with a related test, a stale decision and a previous failure](assets/rc4-preflight.png)

For this example project the equivalent commands are

```sh
agentmemory git preflight --file services/catalog.py --file pyproject.toml --json
agentmemory git impact --file services/catalog.py --depth 2
agentmemory git hotspots
agentmemory git cochange --file services/catalog.py
agentmemory git onboarding
```

Budgeted CLI examples (`0.2.0` and later):

```sh
agentmemory git preflight --file services/catalog.py --byte-budget 1024 --json
agentmemory git onboarding --package packages/catalog --byte-budget 8192 --json
```

Choose **Overview → Start onboarding** to copy a project or package report. The dashboard fits this report to 8,192 bytes. Inspect the omitted count. CLI reports are unbudgeted by default; pass `--byte-budget` (1,024 to 32,768 UTF-8 bytes) to `git preflight`, `git risk`, or `git onboarding` to reproduce MCP record selection and omission counts (the budget applies to the report payload, separate from terminal formatting). Use `--db` after each subcommand for a custom database.

### Reading the evidence

- A confirmed decision is a saved project record. A changed file, a conflict, a pending link or unverifiable history can require review. A flagged decision withholds its prior advice. Check the original and its revisions locally.
- Observed events cite Git evidence. A commit subject can be wrong or malicious. The reason for a change remains unknown unless there is evidence.
- Inferred relationships include possible imports, name matches, co-changes and exact inverse candidates. Direct and second-level traversal use reverse import and package edges. Test matches use imports, co-change or naming hints. No test is executed by these reports.
- Explicit reverts and possible inverses are separate. The latter compare complete path, mode and blob transitions within a linear scan segment. Merges break the chain. Excluded, truncated, binary and partial inversions cannot establish a match. A dependency returning after removal in scan order is a possible reintroduction.
- **Hotspots** counts edits and conventional `fix` commits, including line churn. Co-change uses the [existing window limits](git-history-intelligence.md). Frequency says nothing about defect severity.

![Hotspots showing commit frequency and lines added or removed](assets/rc4-hotspots.png)

## Manage explicit links

Open **Git Intelligence → Decisions → Manage evidence**. Choose the link type, review its IDs and select **Add or reconfirm** or **Remove link**. The original Git finding review dialog can also promote a candidate or link it to an active decision. Use your own IDs and a reachable commit hash of at least seven characters in these examples.

```sh
agentmemory git decisions --file services/catalog.py
agentmemory git decisions --decision-id 14
agentmemory git decisions --decision-id 14 --impact --json
agentmemory git decisions --decision-id 14 --impact --byte-budget 2048 --json
agentmemory git decisions --commit 87a788a
agentmemory git evidence add --decision-id 14 --commit 87a788a
agentmemory git evidence add --decision-id 14 --error-id 8
agentmemory git evidence add --error-id 8 --file services/catalog.py
agentmemory git evidence remove --decision-id 14 --error-id 8
```

### Historical decision impact (`--impact`)

Pass `--impact` to `agentmemory git decisions` (optionally with `--decision-id`, `--file`, `--commit`, `--byte-budget` 1,024–32,768 UTF-8 bytes, and `--json`), or call the read-only `git_decisions` MCP tool with `{"decision_id":14,"include_impact":true,"byte_budget":8192}`, to inspect what happened to a confirmed decision's linked files and modules after the decision commit using only already saved scan and memory records.

- **Strict separation of evidence:** Each matched decision emits a compact `decision_impact` summary alongside its `decision` record and supporting citations. Post-decision observed history (`observed`: distinct commits, conventional `fix` commits, explicit `revert` commits, exact renames, deletions, non-binary line churn, and linked Error Memory entries) is kept strictly separate from inferred signals (`inferred`: exact-blob `possible_inversions`, current static module/package `dependents`, current `cycles`, and `new_cycles` compared against a compatible `git_previous_scan` baseline when present). Co-occurring history does not prove causality.
- **Explicit unknown and partial coverage:** Decisions with no Git commit evidence, no linked files, or a decision commit outside the saved scan window report `coverage: "unknown"` with explicit `gaps` and `null` post-decision counts rather than zero impact. Shallow clones, quick or narrowed scans, merges in the post-decision window, truncated/excluded changes, or incomplete import/cycle baselines report `coverage: "partial"` with the corresponding gaps.
- **Exact rename chains and path-reuse isolation:** Forward tracking follows exact `R100` renames verified against saved `git_lineage` and explicitly stops at file deletion or path reuse, so commits, errors, dependents, and cycles on a later unrelated file at the same path are excluded (`reused_excluded` / `path_reused`). When an exact rename lands on a name previously used by another file, manual error links on that name cannot identify which file they refer to. The report omits those links and keeps reviews tied to matching commits.
- **Read-only guarantees:** Reading decision impact never runs Git commands for impact calculation, triggers implicit scans, or writes to SQLite. Stale decisions (`needs_review`) continue to withhold prior decision text.

![Decision evidence with the paths and revisions that need review](assets/rc4-decisions.png)

The current decision can link to several commits and errors. Editing it freezes the old links under the prior revision and marks carried links for review. Reconfirm each relevant link or remove it. A full hash can remove an unreachable commit. Direct file evidence takes precedence over other files in a linked commit. A commit-only link maps to paths visible in the saved window. Editing a decision does not rerun any tests.

Archiving hides decisions from active reports. Purging a decision or deleting an error removes its corresponding links. Clearing discovery leaves these explicit links intact and removes the derived scan and its finding reviews. Keep a full [database backup](database-backup.md) before upgrading. A backup contains plaintext project data.

## Limits

Use the same project, worktree and database as the scan. Named projects have no Git context. A stale scan needs a local refresh. Review scope, gaps and omission counts before acting. Scans use committed HEAD history, with working files checked separately for evidence freshness. Shallow or restricted scans can miss earlier changes. The agent may send retrieved material to its provider. Avoid confidential data in all saved records.
