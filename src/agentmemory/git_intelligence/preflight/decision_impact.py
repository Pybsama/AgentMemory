"""Read-only post-decision historical and architectural impact over saved Git scans.

Reads only already persisted scan rows, git_lineage, optional compatible previous scans,
decision evidence commits, and Error Memory links. Never runs Git commands or mutates SQLite.
"""

from __future__ import annotations

import json
from collections import defaultdict

from .. import cache, snapshots
from ..architecture.diff import _cycle_key, _load_rows
from ..architecture.graph import build_graph
from .decision_lineage import post_decision_commits, trace_file
from .history import history
from .risk import FILE_UNREADABLE_LIMITATIONS

HISTORY_BLOCKING_GAPS = frozenset(
    {
        "Shallow history",
        "Excluded changes",
        "Large change truncated",
        "Finding limit",
    }
)
DERIVED_HISTORY_KINDS = frozenset(
    {
        "dependency",
        "config_key",
        "inverse",
        "merge",
        "review",
        "activity",
        "pair",
    }
)


def _load_previous_graph(db, project: str, slot: str, scan_data: dict) -> dict | None:
    """Use the same scope and review filters as the architecture diff."""
    if not all(cache.exists(db, table) for table in ("git_previous_scan", "git_previous_finding", "git_review")):
        return None
    row = db.execute(
        "SELECT info FROM git_previous_scan WHERE project=? AND checkout=?",
        (project, slot),
    ).fetchone()
    if not row:
        return None
    prior = json.loads(row[0])
    if snapshots.scope(prior) != snapshots.scope(scan_data):
        return None
    return build_graph(_load_rows(db, project, slot, previous=True), prior.get("head", ""))


def _build_indexes(db, project: str, slot: str, scan_data: dict, rows: list[dict]) -> dict:
    """Build single-pass lightweight read-only indexes over persisted scan and memory records."""
    head = scan_data["head"]
    config = scan_data.get("config") or {}
    quick = bool(config.get("quick"))

    commit_order: dict[str, int] = {}
    commit_children: dict[str, set[str]] = defaultdict(set)
    merge_commits: set[str] = set()
    changes_by_commit: dict[str, list[dict]] = defaultdict(list)
    inverses_by_commit_path: dict[tuple[str, str], list[dict]] = defaultdict(list)
    review_errors_by_commit_path: dict[tuple[str, str], set[int]] = defaultdict(set)
    current_review_errors_by_path: dict[str, set[int]] = defaultdict(set)
    unreadable_current: dict[str, str] = {}

    for row in rows:
        freshness = row.get("freshness")
        if freshness == "historical":
            oid = row.get("commit", "")
            parents = row.get("parents")
            if oid and isinstance(parents, list):
                if oid not in commit_order:
                    commit_order[oid] = len(commit_order)
                    for parent in parents:
                        commit_children[parent].add(oid)
                if row.get("kind") == "merge" or len(parents) > 1:
                    merge_commits.add(oid)
                if (
                    isinstance(row.get("action"), str)
                    and row.get("path")
                    and row.get("kind") not in DERIVED_HISTORY_KINDS
                ):
                    changes_by_commit[oid].append(row)
            if row.get("kind") == "inverse" and oid and row.get("path"):
                inverses_by_commit_path[(oid, row["path"])].append(row)
            if row.get("error") and oid and row.get("path"):
                review_errors_by_commit_path[(oid, row["path"])].add(int(row["error"]))
        elif freshness == "current":
            path = row.get("path", "")
            if row.get("error") and path:
                current_review_errors_by_path[path].add(int(row["error"]))
            limitation = row.get("limitation", "")
            if path and limitation in FILE_UNREADABLE_LIMITATIONS:
                unreadable_current[path] = limitation

    lineage_by_head: dict[str, dict] = {}
    if cache.exists(db, "git_lineage"):
        for path, raw in db.execute(
            "SELECT path, item FROM git_lineage WHERE project=? AND checkout=?",
            (project, slot),
        ):
            lineage_by_head[path] = json.loads(raw)

    evidence_commit_by_decision: dict[int, str] = {}
    if cache.exists(db, "decision_evidence"):
        for dec_id, oid in db.execute(
            "SELECT decision_id, git_commit FROM decision_evidence WHERE project_id=? AND revision_number=0",
            (project,),
        ):
            if oid:
                evidence_commit_by_decision[int(dec_id)] = oid

    pending_errors: dict[int, set[int]] = defaultdict(set)
    pending_commits: dict[int, set[str]] = defaultdict(set)
    if cache.exists(db, "decision_error_links"):
        for decision_id, error_id in db.execute(
            "SELECT decision_id, error_id FROM decision_error_links WHERE project=? AND revision=0 AND pending=1",
            (project,),
        ):
            pending_errors[decision_id].add(error_id)
    if cache.exists(db, "decision_commit_links"):
        for decision_id, commit_id in db.execute(
            "SELECT decision_id, commit_id FROM decision_commit_links WHERE project=? AND revision=0 AND pending=1",
            (project,),
        ):
            pending_commits[decision_id].add(commit_id)

    errors_by_id: dict[int, dict] = {}
    if cache.exists(db, "error_memory"):
        for err_id, err_text, solution in db.execute(
            "SELECT id, error, solution FROM error_memory WHERE project_id=? ORDER BY id DESC",
            (project,),
        ):
            errors_by_id[int(err_id)] = {
                "error_id": int(err_id),
                "error": err_text,
                "solution": solution,
            }

    manual_errors_by_path: dict[str, set[int]] = defaultdict(set)
    error_files_by_id: dict[int, set[str]] = defaultdict(set)
    for (_, path), err_ids in review_errors_by_commit_path.items():
        for err_id in err_ids:
            error_files_by_id[err_id].add(path)
    for path, err_ids in current_review_errors_by_path.items():
        for err_id in err_ids:
            error_files_by_id[err_id].add(path)
    if cache.exists(db, "error_file_links"):
        for err_id, path in db.execute(
            "SELECT error_id, path FROM error_file_links WHERE project=?",
            (project,),
        ):
            eid = int(err_id)
            manual_errors_by_path[path].add(eid)
            error_files_by_id[eid].add(path)

    curr_graph = None
    mod_dependents: dict[str, list[dict]] = defaultdict(list)
    pkg_dependents: dict[str, list[dict]] = defaultdict(list)
    mod_cycles: dict[str, list[dict]] = defaultdict(list)
    pkg_cycles: dict[str, list[dict]] = defaultdict(list)
    manifest_to_pkg: dict[str, str] = {}
    prev_cycle_keys: set[tuple[str, str, tuple[str, ...]]] | None = None
    prev_cycle_stats: dict | None = None

    if not quick:
        curr_graph = build_graph(rows, head)
        for edge in curr_graph["module_edges"]:
            if edge["source"] != edge["target"]:
                mod_dependents[edge["target"]].append(edge)
        for edge in curr_graph["package_edges"]:
            if edge["source"] != edge["target"]:
                pkg_dependents[edge["target"]].append(edge)
        for cycle in curr_graph["cycles"]:
            nodes = set(cycle.get("nodes") or ())
            if cycle.get("scope") == "module":
                for node in nodes:
                    mod_cycles[node].append(cycle)
            elif cycle.get("scope") == "package":
                for node in nodes:
                    pkg_cycles[node].append(cycle)
        for pkg_root, pkg_info in curr_graph["packages"].items():
            for manifest_path in pkg_info.get("manifests") or ():
                manifest_to_pkg[manifest_path] = pkg_root

        prev_graph = _load_previous_graph(db, project, slot, scan_data)
        if prev_graph is not None:
            prev_cycle_keys = {_cycle_key(c) for c in prev_graph["cycles"]}
            prev_cycle_stats = prev_graph["cycle_stats"]

    return {
        "head": head,
        "quick": quick,
        "narrowed": bool(config.get("prefix") or config.get("exclude")),
        "report_gaps": list(scan_data.get("gaps") or ()),
        "commit_order": commit_order,
        "commit_children": commit_children,
        "merge_commits": merge_commits,
        "changes_by_commit": changes_by_commit,
        "inverses_by_commit_path": inverses_by_commit_path,
        "review_errors_by_commit_path": review_errors_by_commit_path,
        "current_review_errors_by_path": current_review_errors_by_path,
        "unreadable_current": unreadable_current,
        "lineage_by_head": lineage_by_head,
        "evidence_commit_by_decision": evidence_commit_by_decision,
        "pending_errors": pending_errors,
        "pending_commits": pending_commits,
        "errors_by_id": errors_by_id,
        "manual_errors_by_path": manual_errors_by_path,
        "error_files_by_id": error_files_by_id,
        "curr_graph": curr_graph,
        "mod_dependents": mod_dependents,
        "pkg_dependents": pkg_dependents,
        "mod_cycles": mod_cycles,
        "pkg_cycles": pkg_cycles,
        "manifest_to_pkg": manifest_to_pkg,
        "prev_cycle_keys": prev_cycle_keys,
        "prev_cycle_stats": prev_cycle_stats,
    }


def _architecture_for(idx: dict, tracked_files: list[dict]) -> dict:
    """Compute current architectural dependents and cycle status for verified current paths."""
    curr_graph = idx["curr_graph"]
    if curr_graph is None:
        return {
            "coverage": "unknown",
            "gaps": ["Quick scan"],
            "dependents": None,
            "cycles": None,
            "new_cycles": None,
            "dependent_items": [],
            "cycle_items": [],
        }

    active_paths = sorted({tf["current_path"] for tf in tracked_files if tf["current_path"] is not None})
    has_unknown_file = any(tf["status"] == "unknown" for tf in tracked_files)
    if not active_paths:
        if has_unknown_file:
            return {
                "coverage": "unknown",
                "gaps": ["Current file path unknown"],
                "dependents": None,
                "cycles": None,
                "new_cycles": None,
                "dependent_items": [],
                "cycle_items": [],
            }
        # All linked files were explicitly deleted.
        return {
            "coverage": "not_applicable",
            "gaps": [],
            "dependents": 0,
            "cycles": 0,
            "new_cycles": 0 if idx["prev_cycle_keys"] is not None else None,
            "dependent_items": [],
            "cycle_items": [],
        }

    modules = curr_graph["modules"]
    manifest_to_pkg = idx["manifest_to_pkg"]
    tracked_modules = [p for p in active_paths if p in modules]
    tracked_packages: set[str] = set()
    for p in active_paths:
        if p in manifest_to_pkg:
            tracked_packages.add(manifest_to_pkg[p])
        elif p in modules:
            pkg = modules[p]["package"]
            if pkg in curr_graph["packages"] and (
                idx["pkg_dependents"].get(pkg) or idx["pkg_cycles"].get(pkg)
            ):
                tracked_packages.add(pkg)

    if not tracked_modules and not tracked_packages:
        return {
            "coverage": "unknown",
            "gaps": ["No scanned code module or manifest"],
            "dependents": None,
            "cycles": None,
            "new_cycles": None,
            "dependent_items": [],
            "cycle_items": [],
        }

    arch_gaps: list[str] = []
    if idx["narrowed"]:
        arch_gaps.append("Narrowed scan")
    if has_unknown_file:
        arch_gaps.append("Incomplete file lineage")

    dep_keys: set[tuple[str, str, str]] = set()
    dependent_items: list[dict] = []
    for target in tracked_modules:
        mod = modules[target]
        if mod.get("package_import_truncated") or mod.get("limitation"):
            arch_gaps.append("Incomplete import parsing")
        mod_stat = curr_graph["cycle_stats"]["module_by_package"].get(mod["package"], {})
        if mod_stat.get("incomplete"):
            arch_gaps.append("Incomplete cycle analysis")
        for edge in idx["mod_dependents"].get(target, ()):
            key = ("import", edge["source"], target)
            if key in dep_keys:
                continue
            dep_keys.add(key)
            dependent_items.append(
                {
                    "kind": "dependent",
                    "via": "import",
                    "path": edge["source"],
                    "target": target,
                    "basis": edge.get("basis", "inferred"),
                    "commit": edge.get("commit", idx["head"]),
                }
            )

    if tracked_packages and curr_graph["cycle_stats"]["package"].get("incomplete"):
        arch_gaps.append("Incomplete cycle analysis")
    for pkg in sorted(tracked_packages):
        for edge in idx["pkg_dependents"].get(pkg, ()):
            key = ("package_edge", edge["source"], pkg)
            if key in dep_keys:
                continue
            dep_keys.add(key)
            dependent_items.append(
                {
                    "kind": "dependent",
                    "via": "package_edge",
                    "path": edge["source"],
                    "target": pkg,
                    "basis": edge.get("basis", "inferred"),
                    "commit": edge.get("commit", idx["head"]),
                }
            )

    seen_cycles: dict[tuple[str, str, tuple[str, ...]], dict] = {}
    for target in tracked_modules:
        for cycle in idx["mod_cycles"].get(target, ()):
            seen_cycles.setdefault(_cycle_key(cycle), cycle)
    for pkg in sorted(tracked_packages):
        for cycle in idx["pkg_cycles"].get(pkg, ()):
            seen_cycles.setdefault(_cycle_key(cycle), cycle)

    prev_keys = idx["prev_cycle_keys"]
    compared = prev_keys is not None
    if compared and idx["prev_cycle_stats"]:
        if tracked_packages and idx["prev_cycle_stats"]["package"].get("incomplete"):
            arch_gaps.append("Incomplete prior cycle baseline")
        for target in tracked_modules:
            pkg = modules[target]["package"]
            if idx["prev_cycle_stats"]["module_by_package"].get(pkg, {}).get("incomplete"):
                arch_gaps.append("Incomplete prior cycle baseline")

    cycle_items: list[dict] = []
    new_cycles = 0 if compared else None
    for ckey in sorted(seen_cycles):
        cy = seen_cycles[ckey]
        is_new = (ckey not in prev_keys) if compared else None
        if is_new:
            new_cycles = (new_cycles or 0) + 1
        entry = {
            "kind": "cycle",
            "scope": cy["scope"],
            "package": cy.get("package", ""),
            "nodes": cy["nodes"],
            "edges": cy.get("edges", []),
            "basis": cy.get("basis", "inferred"),
            "commit": cy.get("commit", idx["head"]),
            "newly_observed": is_new,
            "reason": cy.get("reason", "Directed dependency cycle"),
        }
        cycle_items.append(entry)

    dedup_gaps = list(dict.fromkeys(arch_gaps))
    coverage = "partial" if dedup_gaps else "complete"
    return {
        "coverage": coverage,
        "gaps": dedup_gaps,
        "dependents": len(dependent_items),
        "cycles": len(cycle_items),
        "new_cycles": new_cycles,
        "dependent_items": dependent_items,
        "cycle_items": cycle_items,
    }


def summarize_decision_impact(
    db,
    project: str,
    slot: str,
    scan_data: dict,
    rows: list[dict],
    decisions: list[dict],
) -> list[dict]:
    """Build read-only decision impact summaries and supporting detail items for matched decisions."""
    if not decisions:
        return []

    idx = _build_indexes(db, project, slot, scan_data, rows)
    report_gaps = idx["report_gaps"]
    blocking_scan_gaps = [gap for gap in report_gaps if gap in HISTORY_BLOCKING_GAPS]

    impact_items: list[dict] = []
    lineage_items: list[dict] = []

    # Shared deduplicated supporting items across matched decisions, ordered deterministically.
    error_decision_links: dict[int, set[int]] = defaultdict(set)
    error_path_links: dict[int, set[int]] = defaultdict(set)
    observed_rows_by_key: dict[tuple[str, str, str], dict] = {}
    observed_row_decisions: dict[tuple[str, str, str], set[int]] = defaultdict(set)
    observed_paths: set[str] = set()
    dependent_items_map: dict[tuple[str, str, str], dict] = {}
    dependent_decisions: dict[tuple[str, str, str], set[int]] = defaultdict(set)
    cycle_items_map: dict[tuple[str, str, tuple[str, ...]], dict] = {}
    cycle_decisions: dict[tuple[str, str, tuple[str, ...]], set[int]] = defaultdict(set)

    for dec in decisions:
        did = int(dec["decision_id"])
        linked_files = sorted(set(dec.get("files") or ()))
        ev_commit = idx["evidence_commit_by_decision"].get(did)
        all_commits = list(dec.get("commits") or ())

        gaps: list[str] = []
        decision_commit: str | None = None
        if ev_commit:
            decision_commit = ev_commit
        elif idx["pending_commits"].get(did):
            gaps.append("Unconfirmed commit link after decision revision")
        elif len(all_commits) == 1:
            decision_commit = all_commits[0]
        elif not all_commits:
            gaps.append("No Git evidence")
        else:
            gaps.append("Ambiguous decision commit")

        if not linked_files:
            gaps.append("No linked files")

        window_reaches = False
        post_commits: list[str] = []
        if decision_commit is not None and linked_files:
            window_reaches, post_commits, win_gaps = post_decision_commits(idx, decision_commit)
            gaps.extend(win_gaps)
        elif decision_commit is not None:
            in_win, _, win_gaps = post_decision_commits(idx, decision_commit)
            if not in_win:
                gaps.extend(win_gaps)

        # Include history-blocking scan gaps (e.g. Shallow history, Excluded changes).
        for gap in blocking_scan_gaps:
            if gap not in gaps:
                gaps.append(gap)
        if idx["quick"]:
            gaps.append("Quick scan")
        if idx["narrowed"]:
            gaps.append("Narrowed scan")

        # A changed source file can require review even if the human link is still valid.
        direct_err_ids = set(dec.get("error_ids") or ()) & idx["errors_by_id"].keys()
        direct_err_ids.difference_update(idx["pending_errors"].get(did, ()))
        for eid in direct_err_ids:
            error_decision_links[eid].add(did)

        if not window_reaches or not linked_files:
            path_err_ids: set[int] = set()
            for path in linked_files:
                path_err_ids.update(idx["manual_errors_by_path"].get(path, ()))
            path_err_ids.intersection_update(idx["errors_by_id"])
            for eid in path_err_ids:
                error_path_links[eid].add(did)

            all_err_ids = direct_err_ids | path_err_ids
            dedup_gaps = list(dict.fromkeys(gaps))
            impact_items.append(
                {
                    "kind": "decision_impact",
                    "decision_id": did,
                    "decision_status": dec["status"],
                    "decision_commit": decision_commit,
                    "coverage": "unknown",
                    "gaps": dedup_gaps,
                    "observed": {
                        "commits": None,
                        "fixes": None,
                        "reverts": None,
                        "renames": None,
                        "deletions": None,
                        "added": None,
                        "removed": None,
                        "churn": None,
                        "errors": len(all_err_ids),
                    },
                    "inferred": {
                        "possible_inversions": None,
                        "architecture": "unknown",
                        "dependents": None,
                        "cycles": None,
                        "new_cycles": None,
                    },
                }
            )
            continue

        post_commit_set = set(post_commits)
        tracked_files = [trace_file(idx, path, post_commits, post_commit_set) for path in linked_files]

        all_observed_rows: dict[tuple[str, str, str], dict] = {}
        all_active_pairs: set[tuple[str, str]] = set()
        all_lineage_paths: set[str] = set()
        reused_excluded = 0
        renames_count = 0
        deletions_count = 0

        for tf in tracked_files:
            gaps.extend(tf["gaps"])
            if tf["path_reused"]:
                reused_excluded += 1
            renames_count += len(tf["lineage"])
            if tf["status"] == "deleted":
                deletions_count += 1
            all_active_pairs.update(tf["active_pairs"])
            all_lineage_paths.update(tf["lineage_paths"])
            for row in tf["observed_rows"]:
                rkey = (row["commit"], row["path"], row.get("id", ""))
                all_observed_rows[rkey] = row
                observed_rows_by_key[rkey] = row
                observed_row_decisions[rkey].add(did)
                observed_paths.add(row["path"])
                if row.get("previous"):
                    observed_paths.add(row["previous"])

            lineage_item = {
                "kind": "decision_lineage",
                "decision_id": did,
                "original_path": tf["original_path"],
                "current_path": tf["current_path"],
                "status": tf["status"],
                "lineage": tf["lineage"],
                "basis": "observed",
            }
            if tf["deleted_in_commit"]:
                lineage_item["deleted_in_commit"] = tf["deleted_in_commit"]
            if tf["path_reused"]:
                lineage_item["path_reused"] = True
            lineage_items.append(lineage_item)

            if tf["current_path"] and tf["current_path"] in idx["unreadable_current"]:
                gaps.append(idx["unreadable_current"][tf["current_path"]])

        # Observed counts (distinct commits, fixes, explicit reverts, non-binary line churn).
        unique_rows = list(all_observed_rows.values())
        touched_commits = {r["commit"] for r in unique_rows}
        fix_commits = {r["commit"] for r in unique_rows if r.get("kind") == "fix"}
        revert_commits = {r["commit"] for r in unique_rows if r.get("kind") == "revert"}
        lines_added = sum(int(r.get("added") or 0) for r in unique_rows if not r.get("binary"))
        lines_removed = sum(int(r.get("removed") or 0) for r in unique_rows if not r.get("binary"))
        binary_changes = sum(1 for r in unique_rows if r.get("binary"))
        if binary_changes:
            gaps.append("Binary changes excluded from churn")

        # Inferred possible inversions strictly matched on verified active (commit, path) pairs.
        inversion_commits: set[str] = set()
        for pair in all_active_pairs:
            for inv in idx["inverses_by_commit_path"].get(pair, ()):
                inversion_commits.add(inv["commit"])
                ikey = (inv["commit"], inv["path"], inv.get("id", "inverse"))
                observed_rows_by_key[ikey] = inv
                observed_row_decisions[ikey].add(did)
                observed_paths.add(inv["path"])

        # Linked Error Memory entries: direct decision links + verified lineage path links (never post-reuse findings).
        path_err_ids = set()
        for pair in all_active_pairs:
            path_err_ids.update(idx["review_errors_by_commit_path"].get(pair, ()))
        for orig_path in linked_files:
            path_err_ids.update(idx["review_errors_by_commit_path"].get((decision_commit, orig_path), ()))
        for tf in tracked_files:
            if tf["current_path"]:
                path_err_ids.update(idx["current_review_errors_by_path"].get(tf["current_path"], ()))
        for path in all_lineage_paths:
            path_err_ids.update(idx["manual_errors_by_path"].get(path, ()))
        path_err_ids.intersection_update(idx["errors_by_id"])
        for eid in path_err_ids:
            error_path_links[eid].add(did)

        all_err_ids = direct_err_ids | path_err_ids

        # Current architectural dependents and cycles on verified current paths only.
        arch = _architecture_for(idx, tracked_files)
        for dep in arch["dependent_items"]:
            dkey = (dep["via"], dep["path"], dep["target"])
            dependent_items_map.setdefault(dkey, dep)
            dependent_decisions[dkey].add(did)
        for cy in arch["cycle_items"]:
            ckey = _cycle_key(cy)
            cycle_items_map.setdefault(ckey, cy)
            cycle_decisions[ckey].add(did)
        gaps.extend(arch["gaps"])

        dedup_gaps = list(dict.fromkeys(gaps))
        if not idx["quick"] and not idx["narrowed"] and all(tf["status"] == "unknown" for tf in tracked_files):
            coverage = "unknown"
        elif dedup_gaps or arch["coverage"] in ("partial", "unknown"):
            coverage = "partial"
        else:
            coverage = "complete"

        observed_summary: dict[str, int | None] = {
            "commits": len(touched_commits),
            "fixes": len(fix_commits),
            "reverts": len(revert_commits),
            "renames": renames_count,
            "deletions": deletions_count,
            "added": lines_added,
            "removed": lines_removed,
            "churn": lines_added + lines_removed,
            "errors": len(all_err_ids),
        }
        if reused_excluded:
            observed_summary["reused_excluded"] = reused_excluded
        if binary_changes:
            observed_summary["binary_changes"] = binary_changes

        impact_items.append(
            {
                "kind": "decision_impact",
                "decision_id": did,
                "decision_status": dec["status"],
                "decision_commit": decision_commit,
                "coverage": coverage,
                "gaps": dedup_gaps,
                "observed": observed_summary,
                "inferred": {
                    "possible_inversions": len(inversion_commits),
                    "architecture": arch["coverage"],
                    "dependents": arch["dependents"],
                    "cycles": arch["cycles"],
                    "new_cycles": arch["new_cycles"],
                },
            }
        )

    extra: list[dict] = [*impact_items, *lineage_items]

    # Confirmed linked Error Memory items.
    all_matched_errors = sorted(
        set(error_decision_links) | set(error_path_links),
        reverse=True,
    )
    for eid in all_matched_errors:
        err = idx["errors_by_id"][eid]
        by_dec = error_decision_links.get(eid, set())
        by_path = error_path_links.get(eid, set())
        if by_dec and by_path:
            link_type = "decision_and_path"
        elif by_dec:
            link_type = "decision"
        else:
            link_type = "path"
        extra.append(
            {
                "kind": "error",
                "error_id": eid,
                "error": err["error"],
                "solution": err["solution"],
                "files": sorted(idx["error_files_by_id"].get(eid, ())),
                "decisions": sorted(by_dec | by_path),
                "link_type": link_type,
                "basis": "confirmed",
            }
        )

    # Post-decision observed history + inferred inversion items (reusing preflight/history.py).
    if observed_rows_by_key:
        ordered_rows = sorted(
            observed_rows_by_key.values(),
            key=lambda r: (idx["commit_order"].get(r["commit"], 10**9), r["path"], r.get("kind") == "inverse"),
        )
        by_id_decisions: dict[tuple[str, str, str], list[int]] = {
            k: sorted(v) for k, v in observed_row_decisions.items()
        }
        for item in history(ordered_rows, observed_paths):
            ikey = (item["commit"], item["path"], item.get("id", ""))
            dids = by_id_decisions.get(ikey)
            if dids is None and item.get("kind") == "inverse":
                dids = by_id_decisions.get((item["commit"], item["path"], "inverse"))
            if dids:
                item["decision_ids"] = dids
            extra.append(item)

    # Current architectural dependents and cycles.
    for dkey in sorted(dependent_items_map):
        dep = dict(dependent_items_map[dkey], decision_ids=sorted(dependent_decisions[dkey]))
        extra.append(dep)
    for ckey in sorted(cycle_items_map):
        cy = dict(cycle_items_map[ckey], decision_ids=sorted(cycle_decisions[ckey]))
        extra.append(cy)

    return extra
