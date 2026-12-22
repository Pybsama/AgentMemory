"""Trace a decision through stored parent edges and exact file renames."""

from __future__ import annotations

from collections import deque


def post_decision_commits(idx: dict, decision_commit: str) -> tuple[bool, list[str], list[str]]:
    """Resolve strictly post-decision commits in chronological order (oldest -> newest)."""
    head = idx["head"]
    commit_order = idx["commit_order"]
    if decision_commit == head:
        return True, [], []
    if decision_commit not in commit_order:
        return False, [], ["Decision commit outside scan window"]

    children = idx["commit_children"]
    reachable: set[str] = set()
    queue = deque(children.get(decision_commit, ()))
    while queue:
        oid = queue.popleft()
        if oid in reachable or oid == decision_commit:
            continue
        reachable.add(oid)
        for nxt in children.get(oid, ()):
            if nxt not in reachable:
                queue.append(nxt)

    gaps: list[str] = []
    if head in reachable:
        ordered = sorted(reachable, key=lambda oid: commit_order[oid], reverse=True)
    else:
        # Unemitted commit (empty or excluded-only) broke the parent edge chain.
        earlier = [oid for oid, pos in commit_order.items() if pos < commit_order[decision_commit]]
        if any(oid in idx["merge_commits"] for oid in earlier):
            return False, [], ["Unverifiable ancestry across merge"]
        ordered = sorted(earlier, key=lambda oid: commit_order[oid], reverse=True)
        gaps.append("Unemitted commit in window")

    if any(oid in idx["merge_commits"] for oid in ordered):
        gaps.append("Merge in window")
    return True, ordered, gaps


def _ambiguous_destinations(idx: dict, renames: list[dict], current: str | None) -> set[str]:
    """Find rename destinations vacated by another file in the saved history."""
    destinations = {
        hop["path"]: hop["commit"] for hop in renames
        if hop["path"] in idx["manual_errors_by_path"]
    }
    if not destinations:
        return set()

    # Moving back to an earlier name can be part of this file's own history,
    # including moves before the decision. A manual link has no commit to check.
    saved = idx["lineage_by_head"].get(current, {}).get("lineage") or ()
    own_moves = {(hop["commit"], hop["previous_path"]) for hop in [*saved, *renames]}
    ambiguous: set[str] = set()
    for oid, changes in idx["changes_by_commit"].items():
        for row in changes:
            if row["action"] == "D":
                path = row["path"]
            elif row["action"].startswith("R"):
                path = row.get("previous")
                if (oid, path) in own_moves:
                    continue
            else:
                continue
            if path not in destinations or path in ambiguous:
                continue
            # A sibling branch in the scan is not necessarily an ancestor.
            arrival = destinations[path]
            if oid == arrival or arrival in post_decision_commits(idx, oid)[1]:
                ambiguous.add(path)
    return ambiguous


def trace_file(idx: dict, orig_path: str, post_commits: list[str], post_commit_set: set[str]) -> dict:
    """Step forward chronologically along exact rename lineage; stop at deletion or path reuse."""
    current: str | None = orig_path
    status = "active"
    deleted_in_commit: str | None = None
    reused_paths: set[str] = set()
    rename_chain: list[dict] = []
    observed_rows: list[dict] = []
    active_pairs: set[tuple[str, str]] = set()
    lineage_paths: set[str] = {orig_path}
    retired_paths: set[str] = set()
    gaps: list[str] = []
    saw_merge = False

    changes_by_commit = idx["changes_by_commit"]
    merge_commits = idx["merge_commits"]
    lineage_by_head = idx["lineage_by_head"]

    for oid in post_commits:
        changes = changes_by_commit.get(oid, ())
        if retired_paths:
            reused_paths.update(
                row["path"] for row in changes
                if row["path"] in retired_paths and (row["action"] == "A" or row["action"].startswith("R"))
            )
        if current is None:
            continue
        if oid in merge_commits:
            saw_merge = True
            continue

        direct = [r for r in changes if r["path"] == current and r["action"] != "R100"]
        renames_out = [r for r in changes if r["action"] == "R100" and r.get("previous") == current]
        renames_in = [r for r in changes if r["action"] == "R100" and r["path"] == current]
        other_renames = [
            r
            for r in changes
            if r["action"].startswith("R")
            and r["action"] != "R100"
            and (r.get("previous") == current or r["path"] == current)
        ]

        if (
            len(renames_out) > 1
            or other_renames
            or (renames_in and not renames_out)
            or (renames_out and any(r["action"] != "A" for r in direct))
        ):
            status = "unknown"
            current = None
            gaps.append("Ambiguous rename history")
            continue

        if len(renames_out) == 1:
            row = renames_out[0]
            if row.get("old") != row.get("new"):
                status = "unknown"
                current = None
                gaps.append("Inexact rename history")
                continue
            new_path = row["path"]
            observed_rows.append(row)
            active_pairs.add((oid, new_path))
            rename_chain.append({"previous_path": current, "path": new_path, "commit": oid})
            retired_paths.add(current)
            if renames_in or any(r["action"] == "A" and r["path"] == current for r in direct):
                reused_paths.add(current)
            current = new_path
            lineage_paths.add(current)
            status = "renamed"
            continue

        for row in direct:
            action = row["action"]
            if action == "M":
                observed_rows.append(row)
                active_pairs.add((oid, current))
            elif action == "D":
                observed_rows.append(row)
                active_pairs.add((oid, current))
                retired_paths.add(current)
                deleted_in_commit = oid
                status = "deleted"
                current = None
                break
            elif action == "A":
                # Path recreated after decision commit without observed deletion/rename.
                reused_paths.add(current)
                retired_paths.add(current)
                status = "unknown"
                current = None
                gaps.append("Reused path without deletion")
                break
            else:
                status = "unknown"
                current = None
                gaps.append("Unsupported file transition")
                break

    # Cross-check surviving file against saved HEAD git_lineage.
    if current is not None:
        if current not in lineage_by_head:
            if idx["quick"]:
                # Quick scans only index manifests in HEAD tree/git_lineage; keep observed history
                # while leaving current HEAD path unverified for non-manifest files.
                current = None
                status = "unknown"
            elif idx["narrowed"]:
                current = None
                status = "unknown"
                gaps.append("Outside narrowed scan scope")
            else:
                status = "unknown"
                current = None
                gaps.append("Absent from HEAD without deletion")
        else:
            chain = lineage_by_head[current]
            created = chain.get("created")
            if created and created in post_commit_set:
                # Current HEAD file was created strictly after the decision commit (reused path).
                reused_paths.add(current)
                status = "unknown"
                current = None
                gaps.append("HEAD path created after decision")
            else:
                chain_hops = {
                    (h["commit"], h["previous_path"]): h["path"] for h in chain.get("lineage") or ()
                }
                rename_commits = {hop["commit"] for hop in rename_chain}
                # Verify saved git_lineage hops for this HEAD file agree with the tracked rename chain.
                if rename_chain and not saw_merge:
                    for hop in rename_chain:
                        if chain_hops.get((hop["commit"], hop["previous_path"])) != hop["path"]:
                            if chain.get("stop") in ("merge or truncated change", "excluded change"):
                                gaps.append("Incomplete rename lineage")
                            else:
                                status = "unknown"
                                current = None
                                gaps.append("Incomplete rename lineage")
                            break
                if current is not None:
                    for hop in chain.get("lineage") or ():
                        if hop["commit"] in post_commit_set and hop["commit"] not in rename_commits:
                            reused_paths.add(current)
                            status = "unknown"
                            current = None
                            gaps.append("HEAD lineage diverged")
                            break
                if current is not None and chain.get("stop") in ("ambiguous path", "missing or ambiguous history"):
                    gaps.append("Incomplete rename lineage")

    lineage_paths -= _ambiguous_destinations(idx, rename_chain, current)
    return {
        "original_path": orig_path,
        "current_path": current,
        "status": status,
        "lineage": rename_chain,
        "deleted_in_commit": deleted_in_commit,
        "path_reused": bool(reused_paths),
        "observed_rows": observed_rows,
        "active_pairs": active_pairs,
        # Manual file links have no commit. A reused name cannot identify the old file.
        "lineage_paths": lineage_paths - reused_paths - (retired_paths & lineage_by_head.keys()),
        "gaps": gaps,
    }
