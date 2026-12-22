"""Deterministic V1 detection of reintroduced dependencies, reverted blobs, and deleted files."""

from __future__ import annotations

from collections import defaultdict

from .diff import manifest_ecosystem, normalize_dependency

LIMITATION = "Revert records what changed, not why; verify linked evidence."
CROSS_MANIFEST_LIMITATION = (
    "Removed in another manifest in the same ecosystem; verify whether this package shares that constraint."
)
DECLARED_REVERT_LIMITATION = (
    "Author-declared revert without verified inversion in scan scope; check commit history before acting."
)
INFERRED_INVERSE_LIMITATION = (
    "Inferred reversal candidate; verify the historical commit before acting."
)
CROSS_PATH_BLOB_LIMITATION = (
    "Cross-path blob match proves identical content, not reverted behavior; verify whether this is boilerplate."
)
EMPTY_BLOBS = frozenset(
    {
        "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",
        "473a0f4c3be8a93681a267e3b1e9a7dcda1185436fe141f7749120a303721813",
    }
)


def _linked_ids(
    paths: set[str], commit: str, decisions: list[dict], errors: list[dict]
) -> tuple[list[int], list[int]]:
    decision_ids = sorted(
        {
            int(row["decision_id"])
            for row in decisions
            if paths.intersection(row.get("files") or [])
            or (commit and (row.get("git_commit") == commit or commit in (row.get("commits") or [])))
        }
    )
    decision_set = set(decision_ids)
    error_ids = sorted(
        {
            int(row["error_id"])
            for row in errors
            if paths.intersection(row.get("files") or []) or decision_set.intersection(row.get("decisions") or [])
        }
    )
    return decision_ids, error_ids


def detect_reintroduced(
    diff_entries: list[dict],
    dep_deltas: list[dict],
    saved_rows: list[dict],
    decisions: list[dict],
    errors: list[dict],
    *,
    lineage_by_path: dict[str, set[str]] | None = None,
    config_key_deltas: list[dict] | None = None,
) -> list[dict]:
    """Return deterministic, evidence-backed reintroduction warnings for an incoming diff."""
    warnings: list[dict] = []
    lineage_map = lineage_by_path or {}

    # Index historical removed dependencies & config keys by (ecosystem, key), preserving topo-order (latest first).
    removed_deps: dict[tuple[str, str], list[dict]] = defaultdict(list)
    removed_config_keys: dict[tuple[str, str], list[dict]] = defaultdict(list)
    reverted_blobs: dict[str, list[dict]] = defaultdict(list)
    deleted_paths: dict[str, dict] = {}
    change_old_by_commit_path: dict[tuple[str, str], str] = {}

    for row in saved_rows:
        if "action" in row and row.get("commit") and row.get("path"):
            old_oid = str(row.get("old") or "")
            if old_oid.strip("0"):
                change_old_by_commit_path[(row["commit"], row["path"])] = old_oid

    for row in saved_rows:
        kind = row.get("kind")
        if kind == "dependency":
            title = str(row.get("title") or "")
            if title.startswith("Removed "):
                manifest_path = str(row.get("path") or "")
                ecosystem = manifest_ecosystem(manifest_path)
                dep_raw = str(row.get("dependency") or title.removeprefix("Removed ")).strip()
                if ecosystem and dep_raw:
                    norm = normalize_dependency(ecosystem, dep_raw)
                    removed_deps[(ecosystem, norm)].append(row)
        elif kind == "config_key":
            title = str(row.get("title") or "")
            if row.get("action") == "removed" or title.startswith("Removed "):
                manifest_path = str(row.get("path") or "")
                ecosystem = str(row.get("ecosystem") or manifest_ecosystem(manifest_path))
                cfg_key = str(row.get("config_key") or title.removeprefix("Removed ")).strip()
                if ecosystem and cfg_key:
                    removed_config_keys[(ecosystem, cfg_key)].append(row)
        elif kind == "revert":
            old_oid = str(row.get("old") or "")
            if old_oid.strip("0") and old_oid not in EMPTY_BLOBS:
                reverted_blobs[old_oid].append(row)
        elif kind == "inverse":
            old_oid = change_old_by_commit_path.get((row.get("commit", ""), row.get("path", "")), "")
            if old_oid.strip("0") and old_oid not in EMPTY_BLOBS:
                reverted_blobs[old_oid].append(row)
        if row.get("action") == "D" and row.get("path"):
            deleted_paths.setdefault(row["path"], row)

    # Signal 1: Ecosystem- & manifest-scoped dependency reintroduction.
    seen_dep: set[tuple[str, str, str]] = set()
    for delta in dep_deltas:
        path = delta["path"]
        ecosystem = delta.get("ecosystem") or manifest_ecosystem(path)
        if not ecosystem:
            continue
        known_paths = {path}
        if delta.get("previous_path"):
            known_paths.add(delta["previous_path"])
        known_paths.update(lineage_map.get(path, set()))

        for dep in delta.get("added", []):
            norm = normalize_dependency(ecosystem, dep)
            key = (path, ecosystem, norm)
            if key in seen_dep:
                continue
            candidates = removed_deps.get((ecosystem, norm))
            if not candidates:
                continue
            seen_dep.add(key)

            # Prefer exact same-manifest removal, then verified renamed-manifest lineage, then contextual cross-manifest.
            same_match = next((c for c in candidates if c.get("path") == path), None)
            rename_match = (
                None if same_match is not None else next((c for c in candidates if c.get("path") in known_paths), None)
            )
            if same_match is not None:
                prior = same_match
                match_scope = "same_manifest"
                basis = "observed"
                confidence = "observed"
                limitation = LIMITATION
            elif rename_match is not None:
                prior = rename_match
                match_scope = "renamed_manifest"
                basis = "observed"
                confidence = "observed"
                limitation = LIMITATION
            else:
                prior = candidates[0]
                match_scope = "cross_manifest"
                basis = "inferred"
                confidence = "inferred"
                limitation = CROSS_MANIFEST_LIMITATION

            commit = prior.get("commit", "")
            hist_manifest = str(prior.get("path") or "")
            link_paths = {path} | ({hist_manifest} if hist_manifest else set())
            dec_ids, err_ids = _linked_ids(link_paths, commit, decisions, errors)
            if match_scope == "same_manifest":
                reason = f"Dependency '{dep}' was previously removed in {commit[:10] or 'history'}."
            elif match_scope == "renamed_manifest":
                reason = (
                    f"Dependency '{dep}' was previously removed from renamed manifest '{hist_manifest}' "
                    f"in {commit[:10] or 'history'}."
                )
            else:
                reason = (
                    f"Same-ecosystem dependency '{dep}' was removed from another manifest '{hist_manifest}' "
                    f"in {commit[:10] or 'history'}."
                )

            item = {
                "kind": "reintroduced_change",
                "signal": "dependency",
                "ecosystem": ecosystem,
                "match_scope": match_scope,
                "basis": basis,
                "confidence": confidence,
                "path": path,
                "dependency": dep,
                "historical_commit": commit,
                "reason": reason,
                "limitation": limitation,
            }
            if hist_manifest and hist_manifest != path:
                item["historical_manifest"] = hist_manifest
            if dec_ids:
                item["decision_ids"] = dec_ids
            if err_ids:
                item["error_ids"] = err_ids
            warnings.append(item)

    # Signal 2 & 3: Exact reverted blob restoration (with evidence & path separation) and deleted file restoration.
    for entry in diff_entries:
        path = entry["path"]
        action = entry["action"]
        new_oid = str(entry.get("new_oid") or "")
        known_paths = {path}
        if entry.get("previous_path"):
            known_paths.add(entry["previous_path"])
        known_paths.update(lineage_map.get(path, set()))

        if action != "D" and new_oid.strip("0") and new_oid not in EMPTY_BLOBS and new_oid in reverted_blobs:
            candidates = reverted_blobs[new_oid]

            def _blob_rank(row: dict) -> tuple[int, int]:
                hist_p = str(row.get("path") or "")
                p_rank = 0 if hist_p == path else (1 if hist_p in known_paths else 2)
                if row.get("kind") == "revert" and row.get("inverse_in_scope"):
                    r_rank = 0
                elif row.get("kind") == "revert":
                    r_rank = 1
                else:
                    r_rank = 2
                return p_rank, r_rank

            prior = min(candidates, key=_blob_rank)
            hist_path = str(prior.get("path") or "")
            commit = prior.get("commit", "")
            path_match = "same_path" if hist_path == path else ("renamed_path" if hist_path in known_paths else "cross_path")
            if prior.get("kind") == "revert" and prior.get("inverse_in_scope"):
                revert_evidence = "verified_revert"
            elif prior.get("kind") == "revert":
                revert_evidence = "declared_revert"
            else:
                revert_evidence = "inferred_inverse"

            if path_match in ("same_path", "renamed_path") and revert_evidence == "verified_revert":
                basis = "observed"
                confidence = "observed"
                reason = f"Exact blob matches verified revert {commit[:10] or 'history'} at '{hist_path}'."
                limitation = LIMITATION
            elif path_match in ("same_path", "renamed_path") and revert_evidence == "declared_revert":
                basis = "inferred"
                confidence = "inferred"
                reason = (
                    f"Exact blob matches author-declared revert {commit[:10] or 'history'} at '{hist_path}' "
                    "(inversion not verified in scan scope)."
                )
                limitation = DECLARED_REVERT_LIMITATION
            elif path_match in ("same_path", "renamed_path"):
                basis = "inferred"
                confidence = "inferred"
                reason = f"Exact blob matches inferred reversal {commit[:10] or 'history'} at '{hist_path}'."
                limitation = INFERRED_INVERSE_LIMITATION
            else:
                basis = "inferred"
                confidence = "inferred"
                reason = f"Exact blob matches content from {commit[:10] or 'history'} at unrelated path '{hist_path}'."
                limitation = CROSS_PATH_BLOB_LIMITATION

            link_paths = {path} | ({hist_path} if hist_path else set())
            dec_ids, err_ids = _linked_ids(link_paths, commit, decisions, errors)
            item = {
                "kind": "reintroduced_change",
                "signal": "reverted_blob",
                "content_match": "exact_blob",
                "revert_evidence": revert_evidence,
                "path_match": path_match,
                "basis": basis,
                "confidence": confidence,
                "path": path,
                "historical_path": hist_path,
                "blob_oid": new_oid,
                "historical_commit": commit,
                "reason": reason,
                "limitation": limitation,
            }
            if prior.get("kind") == "revert":
                item["inverse_in_scope"] = bool(prior.get("inverse_in_scope"))
            if len(candidates) > 1:
                item["historical_matches"] = len(candidates)
            if dec_ids:
                item["decision_ids"] = dec_ids
            if err_ids:
                item["error_ids"] = err_ids
            warnings.append(item)

        if action == "A" and path in deleted_paths:
            prior = deleted_paths[path]
            commit = prior.get("commit", "")
            dec_ids, err_ids = _linked_ids({path}, commit, decisions, errors)
            item = {
                "kind": "reintroduced_change",
                "signal": "deleted_file",
                "basis": "observed",
                "confidence": "observed",
                "path": path,
                "historical_commit": commit,
                "reason": f"File path '{path}' was previously deleted in {commit[:10] or 'history'}.",
                "limitation": LIMITATION,
            }
            if dec_ids:
                item["decision_ids"] = dec_ids
            if err_ids:
                item["error_ids"] = err_ids
            warnings.append(item)

    # Signal 4: Same-manifest & verified rename-lineage config-key reintroduction (key names only, never values).
    seen_cfg: set[tuple[str, str, str]] = set()
    for delta in config_key_deltas or ():
        path = delta["path"]
        ecosystem = delta.get("ecosystem") or manifest_ecosystem(path)
        if not ecosystem:
            continue
        known_paths = {path}
        if delta.get("previous_path"):
            known_paths.add(delta["previous_path"])
        known_paths.update(lineage_map.get(path, set()))

        for cfg_key in delta.get("added", []):
            key = (path, ecosystem, cfg_key)
            if key in seen_cfg:
                continue
            candidates = removed_config_keys.get((ecosystem, cfg_key))
            if not candidates:
                continue

            same_match = next((c for c in candidates if c.get("path") == path), None)
            rename_match = (
                None if same_match is not None else next((c for c in candidates if c.get("path") in known_paths), None)
            )
            if same_match is not None:
                prior = same_match
                match_scope = "same_manifest"
            elif rename_match is not None:
                prior = rename_match
                match_scope = "renamed_manifest"
            else:
                # Cross-manifest separation: never emit a confirmed warning from an unrelated manifest.
                continue

            seen_cfg.add(key)
            commit = prior.get("commit", "")
            hist_manifest = str(prior.get("path") or "")
            link_paths = {path} | ({hist_manifest} if hist_manifest else set())
            dec_ids, err_ids = _linked_ids(link_paths, commit, decisions, errors)
            if match_scope == "same_manifest":
                reason = f"Configuration key '{cfg_key}' was previously removed in {commit[:10] or 'history'}."
            else:
                reason = (
                    f"Configuration key '{cfg_key}' was previously removed from renamed manifest "
                    f"'{hist_manifest}' in {commit[:10] or 'history'}."
                )
            item = {
                "kind": "reintroduced_change",
                "signal": "config_key",
                "ecosystem": ecosystem,
                "match_scope": match_scope,
                "basis": "observed",
                "confidence": "observed",
                "path": path,
                "config_key": cfg_key,
                "historical_commit": commit,
                "reason": reason,
                "limitation": LIMITATION,
            }
            if hist_manifest and hist_manifest != path:
                item["historical_manifest"] = hist_manifest
            if dec_ids:
                item["decision_ids"] = dec_ids
            if err_ids:
                item["error_ids"] = err_ids
            warnings.append(item)

    return warnings
