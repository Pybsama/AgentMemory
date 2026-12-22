"""Read-only local Git diff inspection without persisting hunks or running repo code."""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from pathlib import Path, PurePosixPath

from packaging.utils import canonicalize_name

from ...project import run_git
from ..history import MANIFESTS, changes
from ..reader import MAX_FILE, MAX_TOTAL, Reader, ScanError, allowed, decode
from ..source import (
    MAX_FACT_BYTES,
    javascript,
    parse_javascript_config_keys,
    parse_javascript_dependencies,
    parse_python_config_keys,
    parse_python_dependencies,
    python_manifest,
)

MAX_DIFF_FILES = 20
REF_PATTERN = re.compile(r"^[A-Za-z0-9._/~^-]{1,128}$")
DIFF_FLAGS = (
    "--raw",
    "--numstat",
    "-z",
    "--no-abbrev",
    "--no-ext-diff",
    "--no-textconv",
    "--no-notes",
    "--no-color",
    "--find-renames=100%",
)

MANIFEST_REASON_MESSAGES = {
    "binary_manifest": "Manifest is binary and cannot be parsed for dependency changes.",
    "oversized_manifest": "Manifest exceeds the size limit for static dependency parsing.",
    "unreadable_working_file": "Working-tree manifest could not be read safely (missing, symlink, or unreadable).",
    "missing_blob": "Manifest Git blob is unavailable for dependency comparison.",
    "unsupported_encoding": "Manifest uses an unsupported text encoding (non-UTF-8).",
    "invalid_toml": "Manifest contains invalid TOML; dependency changes could not be verified.",
    "invalid_json": "Manifest contains invalid JSON; dependency changes could not be verified.",
    "dynamic_dependencies": "Manifest declares dynamic dependencies; static dependency diff is incomplete.",
    "unsupported_dependency_declaration": "Manifest uses an unsupported dependency declaration format.",
    "filtered_dependencies": "Manifest contains dependency declarations filtered by privacy or identifier bounds; dependency diff is incomplete.",
    "filtered_config_keys": "Manifest contains configuration keys filtered by privacy or identifier bounds; config-key diff is incomplete.",
    "truncated_config_keys": "Manifest exceeds configuration key bounds; config-key diff is incomplete.",
}


def manifest_ecosystem(path: str) -> str:
    name = PurePosixPath(path).name
    if name == "pyproject.toml":
        return "python"
    if name == "package.json":
        return "javascript"
    return ""


def normalize_dependency(ecosystem: str, name: str) -> str:
    cleaned = name.strip()
    if ecosystem == "python":
        try:
            return canonicalize_name(cleaned)
        except ValueError:
            return re.sub(r"[-_.]+", "-", cleaned).lower()
    return cleaned.lower()


def _validate_ref(ref: str) -> str:
    if (
        not isinstance(ref, str)
        or not REF_PATTERN.fullmatch(ref)
        or ref.startswith("-")
        or ".." in ref
        or "@{" in ref
        or ref.endswith(".")
        or ref.endswith("/")
        or "//" in ref
    ):
        raise ScanError("Choose a valid local Git revision reference.")
    return ref


def _resolve_commit(reader: Reader, ref: str) -> str:
    cleaned = _validate_ref(ref)
    try:
        raw = reader.git("rev-parse", "--verify", "--end-of-options", f"{cleaned}^{{commit}}")
    except ScanError as error:
        raise ScanError("Local base revision could not be resolved.") from error
    oid = raw.decode("ascii", "ignore").strip()
    if not re.fullmatch(r"[0-9a-f]{40,64}", oid):
        raise ScanError("Local base revision could not be resolved.")
    return oid


def _repo_object_format(reader: Reader) -> str:
    try:
        fmt = reader.git("rev-parse", "--show-object-format").decode("ascii", "ignore").strip().lower()
        if fmt in ("sha1", "sha256"):
            return fmt
    except ScanError:
        pass
    return "sha1"


def _git_blob_oid(raw: bytes, object_format: str = "sha1") -> str:
    header = f"blob {len(raw)}\0".encode("ascii")
    digest = hashlib.sha256 if object_format == "sha256" else hashlib.sha1
    return digest(header + raw).hexdigest()


def _working_tree_attributes(reader: Reader, paths: list[str]) -> tuple[str, dict[str, dict[str, str]]]:
    """Read core.autocrlf and .gitattributes without executing repository filters."""
    autocrlf = ""
    cfg = run_git(reader.root, "config", "--get", "core.autocrlf")
    if cfg.returncode == 0:
        autocrlf = cfg.stdout.decode("ascii", "ignore").strip().lower()
    attrs: dict[str, dict[str, str]] = {}
    if not paths:
        return autocrlf, attrs
    stdin = b"\0".join(p.encode("utf-8") for p in paths) + b"\0"
    try:
        raw = reader.git("check-attr", "--stdin", "-z", "text", "eol", "crlf", "filter", "ident", stdin=stdin)
    except ScanError:
        return autocrlf, attrs
    tokens = raw.split(b"\0")
    for idx in range(0, len(tokens) - 2, 3):
        p = decode(tokens[idx])
        attr = decode(tokens[idx + 1])
        val = decode(tokens[idx + 2])
        if p and attr:
            attrs.setdefault(p, {})[attr] = val
    return autocrlf, attrs


def _read_working_file(root: Path, relative: str) -> tuple[bytes | None, str | None]:
    target = root / relative
    if any(p.is_symlink() or p.is_junction() for p in (target, *target.parents)):
        return None, "unreadable_working_file"
    try:
        info = target.lstat()
        if not target.is_file():
            return None, "unreadable_working_file"
        if info.st_size > MAX_FILE:
            return None, "oversized_manifest"
        return target.read_bytes(), None
    except OSError:
        return None, "unreadable_working_file"


def _read_blobs_with_reasons(reader: Reader, blob_ids: set[str]) -> tuple[dict[str, bytes], dict[str, str]]:
    """Read Git blobs and classify skipped OIDs as oversized_manifest vs missing_blob."""
    if not blob_ids:
        return {}, {}
    ordered = sorted(blob_ids)
    batch = lambda keys: "".join(k + "\n" for k in keys).encode("ascii")
    sizes = reader.git("cat-file", "--batch-check", stdin=batch(ordered))
    wanted: list[str] = []
    reasons: dict[str, str] = {}
    remaining = MAX_TOTAL
    for row in sizes.splitlines():
        fields = row.split()
        if len(fields) == 3 and fields[1] == b"blob":
            oid = fields[0].decode("ascii", "ignore")
            blob_size = int(fields[2])
            if blob_size > min(remaining, MAX_FILE):
                reasons[oid] = "oversized_manifest"
                reader.gaps.add("Missing or oversized blobs")
            else:
                remaining -= blob_size
                wanted.append(oid)
        elif fields:
            oid = fields[0].decode("ascii", "ignore")
            reasons[oid] = "missing_blob"
            reader.gaps.add("Missing or oversized blobs")
    blobs: dict[str, bytes] = {}
    for start in range(0, len(wanted), 128):
        keys = wanted[start : start + 128]
        data = reader.git("cat-file", "--batch", stdin=batch(keys), cap=MAX_TOTAL + 65536)
        offset = 0
        for key in keys:
            reader.check()
            end = data.index(b"\n", offset)
            name, kind, size_bytes = data[offset:end].split()
            if kind != b"blob" or name.decode("ascii", "ignore") != key:
                raise ScanError("Unexpected Git object.")
            offset = end + 1 + int(size_bytes)
            blobs[key] = data[end + 1 : offset]
            offset += 1
    for oid in ordered:
        if oid not in blobs and oid not in reasons:
            reasons[oid] = "missing_blob"
    return blobs, reasons


def _parse_manifest_deps(
    path: str,
    raw: bytes | None,
    *,
    missing_reason: str = "missing_blob",
) -> tuple[dict[str, str] | None, str | None]:
    """Parse manifest dependencies and return (normalized->raw map, None) or (None, privacy-safe reason)."""
    if raw is None:
        return None, missing_reason
    if b"\0" in raw:
        return None, "binary_manifest"
    if len(raw) > MAX_FILE:
        return None, "oversized_manifest"
    text = decode(raw)
    if raw and not text:
        return None, "unsupported_encoding"

    name = PurePosixPath(path).name
    if name == "pyproject.toml":
        try:
            doc = tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            return None, "invalid_toml"
        project = doc.get("project", {})
        if not isinstance(project, dict):
            return None, "unsupported_dependency_declaration"
        dynamic = project.get("dynamic", [])
        if not isinstance(dynamic, list):
            return None, "unsupported_dependency_declaration"
        if "dependencies" in dynamic:
            return None, "dynamic_dependencies"
        accepted, filtered, err_reason = parse_python_dependencies(project.get("dependencies", []))
        if err_reason is not None:
            return None, err_reason
        if filtered:
            return None, "filtered_dependencies"
        try:
            parsed = python_manifest(text)
        except (KeyError, ValueError, TypeError, RecursionError, AttributeError, OverflowError):
            return None, "unsupported_dependency_declaration"
        if len(json.dumps(parsed)) > MAX_FACT_BYTES:
            return None, "oversized_manifest"
        return accepted, None
    if name == "package.json":
        try:
            doc = json.loads(text)
        except json.JSONDecodeError:
            return None, "invalid_json"
        accepted, filtered, err_reason = parse_javascript_dependencies(doc)
        if err_reason is not None:
            return None, err_reason
        if filtered:
            return None, "filtered_dependencies"
        try:
            parsed = javascript(text)
        except (KeyError, ValueError, TypeError, RecursionError, AttributeError, OverflowError):
            return None, "unsupported_dependency_declaration"
        if len(json.dumps(parsed)) > MAX_FACT_BYTES:
            return None, "oversized_manifest"
        return accepted, None
    return None, "unsupported_dependency_declaration"


def _parse_manifest_config_keys(
    path: str,
    raw: bytes | None,
    *,
    missing_reason: str = "missing_blob",
) -> tuple[set[str] | None, int, int, str | None]:
    """Parse privacy-safe manifest config key names (never values)."""
    if raw is None:
        return None, 0, 0, missing_reason
    if b"\0" in raw:
        return None, 0, 0, "binary_manifest"
    if len(raw) > MAX_FILE:
        return None, 0, 0, "oversized_manifest"
    text = decode(raw)
    if raw and not text:
        return None, 0, 0, "unsupported_encoding"
    name = PurePosixPath(path).name
    if name == "pyproject.toml":
        try:
            doc = tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            return None, 0, 0, "invalid_toml"
        keys, filtered, truncated = parse_python_config_keys(doc)
        return set(keys), filtered, truncated, None
    if name == "package.json":
        try:
            doc = json.loads(text)
        except json.JSONDecodeError:
            return None, 0, 0, "invalid_json"
        keys, filtered, truncated = parse_javascript_config_keys(doc)
        return set(keys), filtered, truncated, None
    return None, 0, 0, "unsupported_dependency_declaration"


def read_diff(root: Path, *, target: str, base_ref: str = "") -> dict:
    """Read structured file & manifest-dependency deltas from a local Git diff."""
    if target not in ("staged", "working_tree", "base"):
        raise ScanError("Diff target must be staged, working_tree, or base.")
    if target == "base" and not base_ref:
        raise ScanError("Provide a local base revision when using --base.")
    if target != "base" and base_ref:
        raise ScanError("Base revision is only valid with target='base'.")

    reader = Reader(root)
    base_commit = ""
    if target == "staged":
        args = ("diff", "--cached", *DIFF_FLAGS)
    elif target == "working_tree":
        args = ("diff", *DIFF_FLAGS)
    else:
        base_commit = _resolve_commit(reader, base_ref)
        args = ("diff", *DIFF_FLAGS, f"{base_commit}...HEAD")

    raw = reader.git(*args)
    entries = changes(raw.split(b"\0"), reader, "", "") if raw else []
    excluded_changes = int(reader.metrics.get("skipped_changes") or 0)
    eligible_changes = len(entries)
    detected_changes = eligible_changes + excluded_changes
    gaps: set[str] = set(reader.gaps)
    coverage_reasons: set[str] = set()
    if excluded_changes:
        coverage_reasons.add("excluded_changes")

    truncated_files = max(0, eligible_changes - MAX_DIFF_FILES)
    selected = entries[:MAX_DIFF_FILES]
    if truncated_files:
        coverage_reasons.add("file_limit")
        gaps.add(f"Diff truncated to first {MAX_DIFF_FILES} changed files ({truncated_files} more)")

    # Collect Git blob OIDs needed for manifest parsing (old and new) in one bounded batch.
    blob_ids: set[str] = set()
    for entry in selected:
        if PurePosixPath(entry["path"]).name in MANIFESTS or PurePosixPath(entry["previous"]).name in MANIFESTS:
            if entry["old"].strip("0"):
                blob_ids.add(entry["old"])
            if target != "working_tree" and entry["new"].strip("0"):
                blob_ids.add(entry["new"])

    blobs, blob_reasons = _read_blobs_with_reasons(reader, blob_ids) if blob_ids else ({}, {})
    gaps.update(reader.gaps)

    object_format = _repo_object_format(reader) if target == "working_tree" and selected else "sha1"
    wt_paths = [
        entry["path"]
        for entry in selected
        if target == "working_tree" and entry["action"] != "D" and not entry.get("binary") and allowed(entry["path"])
    ]
    autocrlf, attrs_by_path = _working_tree_attributes(reader, wt_paths) if target == "working_tree" else ("", {})

    normalized: list[dict] = []
    dep_deltas: list[dict] = []
    config_key_deltas: list[dict] = []
    manifest_issues: list[dict] = []
    manifests_seen = 0
    manifests_analyzed = 0

    for entry in selected:
        path = entry["path"]
        previous = entry["previous"]
        if not allowed(path):
            excluded_changes += 1
            detected_changes = eligible_changes + excluded_changes
            coverage_reasons.add("excluded_changes")
            continue
        new_oid = entry["new"]
        working_bytes: bytes | None = None
        working_error: str | None = None
        if target == "working_tree" and entry["action"] != "D" and not entry.get("binary"):
            working_bytes, working_error = _read_working_file(root, path)
            file_attrs = attrs_by_path.get(path, {})
            has_filter = file_attrs.get("filter") not in (None, "", "unspecified", "unset") or (
                file_attrs.get("ident") == "set"
            )
            if has_filter:
                new_oid = ""
                coverage_reasons.add("working_tree_filter_unverified")
                gaps.add("Working-tree blob comparison skipped for files with Git filters or ident attributes")
            elif working_bytes is not None:
                eol = file_attrs.get("eol", "unspecified")
                text_attr = file_attrs.get("text", "unspecified")
                crlf_attr = file_attrs.get("crlf", "unspecified")
                crlf_active = (
                    text_attr in ("set", "auto")
                    or crlf_attr == "set"
                    or eol in ("lf", "crlf")
                    or (text_attr != "unset" and crlf_attr != "unset" and autocrlf in ("true", "input"))
                )
                if b"\r\n" in working_bytes and crlf_active:
                    new_oid = ""
                    coverage_reasons.add("working_tree_eol_normalization")
                    gaps.add("Working-tree blob comparison skipped for CRLF files under Git line-ending normalization")
                else:
                    new_oid = _git_blob_oid(working_bytes, object_format)
            elif working_error:
                new_oid = ""
                coverage_reasons.add(working_error)

        normalized.append(
            {
                "path": path,
                "previous_path": previous if previous != path else "",
                "action": entry["action"],
                "old_oid": entry["old"],
                "new_oid": new_oid,
                "added": entry.get("added"),
                "removed": entry.get("removed"),
                "binary": bool(entry.get("binary")),
            }
        )

        # Compute manifest dependency deltas strictly from old/new manifest blobs, recording any analysis failures.
        new_is_manifest = PurePosixPath(path).name in MANIFESTS
        old_is_manifest = PurePosixPath(previous).name in MANIFESTS
        if not (new_is_manifest or old_is_manifest):
            continue

        manifests_seen += 1
        if entry.get("binary"):
            manifest_issues.append(
                {
                    "path": path,
                    "side": "new" if new_is_manifest else "old",
                    "reason": "binary_manifest",
                    "message": MANIFEST_REASON_MESSAGES["binary_manifest"],
                }
            )
            coverage_reasons.add("binary_manifest")
            gaps.add(f"Manifest dependency analysis unavailable (binary_manifest): {path}")
            continue

        # Parse old side.
        old_deps: dict[str, str] | None
        old_reason: str | None = None
        old_cfg_keys: set[str] | None
        old_cfg_filtered = 0
        old_cfg_truncated = 0
        if not old_is_manifest or not entry["old"].strip("0"):
            old_deps = {}
            old_cfg_keys = set()
        else:
            old_raw = blobs.get(entry["old"])
            old_missing = blob_reasons.get(entry["old"], "missing_blob")
            old_deps, old_reason = _parse_manifest_deps(previous, old_raw, missing_reason=old_missing)
            old_cfg_keys, old_cfg_filtered, old_cfg_truncated, _ = _parse_manifest_config_keys(
                previous, old_raw, missing_reason=old_missing
            )

        # Parse new side.
        new_deps: dict[str, str] | None
        new_reason: str | None = None
        new_cfg_keys: set[str] | None
        new_cfg_filtered = 0
        new_cfg_truncated = 0
        if entry["action"] == "D" or not new_is_manifest:
            new_deps = {}
            new_cfg_keys = set()
        elif target == "working_tree":
            if working_bytes is None and working_error is None:
                working_bytes, working_error = _read_working_file(root, path)
            new_deps, new_reason = _parse_manifest_deps(
                path, working_bytes, missing_reason=working_error or "unreadable_working_file"
            )
            new_cfg_keys, new_cfg_filtered, new_cfg_truncated, _ = _parse_manifest_config_keys(
                path, working_bytes, missing_reason=working_error or "unreadable_working_file"
            )
        else:
            new_raw = blobs.get(entry["new"]) if entry["new"].strip("0") else None
            new_missing = blob_reasons.get(entry["new"], "missing_blob")
            new_deps, new_reason = _parse_manifest_deps(path, new_raw, missing_reason=new_missing)
            new_cfg_keys, new_cfg_filtered, new_cfg_truncated, _ = _parse_manifest_config_keys(
                path, new_raw, missing_reason=new_missing
            )

        if old_cfg_filtered or new_cfg_filtered:
            coverage_reasons.add("filtered_config_keys")
            manifest_issues.append(
                {
                    "path": path if new_cfg_filtered else previous,
                    "side": "new" if new_cfg_filtered else "old",
                    "reason": "filtered_config_keys",
                    "message": MANIFEST_REASON_MESSAGES["filtered_config_keys"],
                }
            )
            gaps.add(
                f"Manifest config-key analysis incomplete (filtered_config_keys): "
                f"{path if new_cfg_filtered else previous}"
            )
        if old_cfg_truncated or new_cfg_truncated:
            coverage_reasons.add("truncated_config_keys")
            manifest_issues.append(
                {
                    "path": path if new_cfg_truncated else previous,
                    "side": "new" if new_cfg_truncated else "old",
                    "reason": "truncated_config_keys",
                    "message": MANIFEST_REASON_MESSAGES["truncated_config_keys"],
                }
            )
            gaps.add(
                f"Manifest config-key analysis incomplete (truncated_config_keys): "
                f"{path if new_cfg_truncated else previous}"
            )

        if old_cfg_keys is not None and new_cfg_keys is not None:
            cfg_eco = manifest_ecosystem(path if new_is_manifest else previous)
            if old_is_manifest and new_is_manifest and manifest_ecosystem(previous) != manifest_ecosystem(path):
                if old_cfg_keys:
                    config_key_deltas.append(
                        {
                            "path": previous,
                            "ecosystem": manifest_ecosystem(previous),
                            "added": [],
                            "removed": sorted(old_cfg_keys),
                        }
                    )
                if new_cfg_keys:
                    config_key_deltas.append(
                        {
                            "path": path,
                            "ecosystem": manifest_ecosystem(path),
                            "added": sorted(new_cfg_keys),
                            "removed": [],
                        }
                    )
            else:
                old_cfg_complete = not (old_cfg_filtered or old_cfg_truncated)
                new_cfg_complete = not (new_cfg_filtered or new_cfg_truncated)
                added_cfg = sorted(new_cfg_keys - old_cfg_keys) if old_cfg_complete else []
                removed_cfg = sorted(old_cfg_keys - new_cfg_keys) if new_cfg_complete else []
                if added_cfg or removed_cfg:
                    cfg_delta = {
                        "path": path if new_is_manifest else previous,
                        "ecosystem": cfg_eco,
                        "added": added_cfg,
                        "removed": removed_cfg,
                    }
                    if previous != path and old_is_manifest and new_is_manifest:
                        cfg_delta["previous_path"] = previous
                    config_key_deltas.append(cfg_delta)

        if old_reason or new_reason:
            if old_reason:
                manifest_issues.append(
                    {
                        "path": previous,
                        "side": "old",
                        "reason": old_reason,
                        "message": MANIFEST_REASON_MESSAGES.get(old_reason, old_reason),
                    }
                )
                coverage_reasons.add(old_reason)
                gaps.add(f"Manifest dependency analysis unavailable ({old_reason}): {previous}")
            if new_reason:
                manifest_issues.append(
                    {
                        "path": path,
                        "side": "new",
                        "reason": new_reason,
                        "message": MANIFEST_REASON_MESSAGES.get(new_reason, new_reason),
                    }
                )
                coverage_reasons.add(new_reason)
                gaps.add(f"Manifest dependency analysis unavailable ({new_reason}): {path}")
            continue

        manifests_analyzed += 1
        assert old_deps is not None and new_deps is not None
        ecosystem = manifest_ecosystem(path if new_is_manifest else previous)
        if old_is_manifest and new_is_manifest and manifest_ecosystem(previous) != manifest_ecosystem(path):
            # Cross-ecosystem rename (e.g., package.json -> pyproject.toml): treat as separate remove/add.
            if old_deps:
                dep_deltas.append(
                    {
                        "path": previous,
                        "ecosystem": manifest_ecosystem(previous),
                        "added": [],
                        "removed": sorted(old_deps.values()),
                    }
                )
            if new_deps:
                dep_deltas.append(
                    {
                        "path": path,
                        "ecosystem": manifest_ecosystem(path),
                        "added": sorted(new_deps.values()),
                        "removed": [],
                    }
                )
            continue

        added_norms = sorted(set(new_deps) - set(old_deps))
        removed_norms = sorted(set(old_deps) - set(new_deps))
        if added_norms or removed_norms:
            delta = {
                "path": path if new_is_manifest else previous,
                "ecosystem": ecosystem,
                "added": [new_deps[n] for n in added_norms],
                "removed": [old_deps[n] for n in removed_norms],
            }
            if previous != path and old_is_manifest and new_is_manifest:
                delta["previous_path"] = previous
            dep_deltas.append(delta)

    if manifests_seen == 0:
        manifest_status = "not_applicable"
    elif not manifest_issues:
        manifest_status = "complete"
    elif manifests_analyzed > 0:
        manifest_status = "partial"
    else:
        manifest_status = "unavailable"

    diff_coverage = {
        "complete": not coverage_reasons and not manifest_issues,
        "manifest_analysis": manifest_status,
        "reasons": sorted(coverage_reasons),
    }
    if manifest_issues:
        diff_coverage["manifest_issue_count"] = len(manifest_issues)
        diff_coverage["manifest_issues"] = manifest_issues

    return {
        "target": target,
        "base_ref": base_ref if target == "base" else "",
        "base_commit": base_commit,
        "detected_changes": detected_changes,
        "eligible_changes": eligible_changes,
        "inspected_changes": len(normalized),
        "excluded_changes": excluded_changes,
        "total_changed": detected_changes,
        "truncated_files": truncated_files,
        "entries": normalized,
        "dependency_deltas": dep_deltas,
        "config_key_deltas": config_key_deltas,
        "diff_coverage": diff_coverage,
        "gaps": sorted(gaps),
    }
