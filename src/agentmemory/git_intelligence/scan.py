"""Freeze the checkout, revalidate reachability, reuse structural facts, switch atomically."""

from pathlib import PurePosixPath
from time import time

from ..evidence import current_checkout
from ..project import ProjectResolutionError, run_git
from . import cache, lineage, snapshots
from .history import MANIFESTS, read_batch, timeline, window
from .reader import Reader, ScanError, allowed, safe
from .workspaces.discovery import nearest
from .workspaces.graph import emit_graph
from .source import analyze, code_map, parser


def context(memory):
    if isinstance(memory.scope, str):
        raise ScanError("Named project. Open a Git worktree without --project.")
    memory.check_binding()
    try:
        checkout = current_checkout(memory.directory)
    except ProjectResolutionError as error:
        if run_git(memory.directory, "symbolic-ref", "-q", "HEAD").returncode == 0 and (
            run_git(memory.directory, "rev-parse", "--verify", "HEAD").returncode != 0
        ):
            return None, "", ""
        raise ScanError("Cannot access the HEAD commit. Check for missing objects.") from error
    directory = memory.directory.absolute()
    # Win32 short names in TEMP may resolve to a longer spelling of the same directory.
    if not directory.resolve().is_relative_to(checkout.root) or any(
        p.is_symlink() or p.is_junction() for p in (directory, *directory.parents)
    ):
        raise ScanError("Open the worktree directly without path redirection.")
    branch = run_git(checkout.root, "symbolic-ref", "--short", "-q", "HEAD")
    name = (
        safe(branch.stdout.decode(errors="replace").strip()) if not branch.returncode else "Detached HEAD"
    )
    return checkout, cache.digest(str(checkout.root)), name or "Branch withheld"


def options(limit=200, prefix="", quick=False, auto=False, exclude=""):
    if (
        type(limit) is not int
        or not 1 <= limit <= 10000
        or type(quick) is not bool
        or type(auto) is not bool
    ):
        raise ScanError("Choose a history window between 1 and 10000.")
    if any(not isinstance(p, str) or (p and not allowed(p)) for p in (prefix, exclude)):
        raise ScanError("Use a safe relative directory.")
    return dict(
        limit=min(limit, 50) if quick else limit, prefix=prefix, quick=quick, auto=auto, exclude=exclude
    )


def records_for(reader, db, project, listing, prefix, exclude, shallow, token):
    records = {}
    missing = {}
    keys = {}
    changes = 0
    for oid, parents, date in listing:
        key = cache.digest(snapshots.FORMAT, prefix, exclude, oid, parents, shallow)
        keys[oid] = key
        value = cache.get(db, project, key)
        records[oid] = dict(parents=parents, date=date)
        if value is None:
            missing[oid] = key
        else:
            records[oid].update(value)
            changes += len(value["changes"])
            if changes > 25000:
                raise ScanError("Change limit reached. Narrow the directory or commit window.")
            reader.gaps.update(value.get("gaps", []))
    reader.metrics["new_commits"] = len(missing)
    for offset in range(0, len(missing), 100):
        batch = list(missing)[offset : offset + 100]
        values = []
        for oid, value in read_batch(reader, batch, prefix, exclude):
            changes += len(value["changes"])
            if changes > 25000:
                raise ScanError("Change limit reached. Narrow the directory or commit window.")
            # Cache only this commit's gaps, never those inherited from a wider window.
            value["gaps"] = []
            if value["excluded"]:
                value["gaps"].append("Excluded changes")
            if value["total"] > len(value["changes"]):
                value["gaps"].append("Large change truncated")
            values.append((keys[oid], value))
            records[oid].update(value)
        cache.save(db, project, values, token)
    return records


def snapshot_coverage(metrics):
    """Extract persistent snapshot coverage counts distinct from per-run execution metrics."""
    metrics = metrics if isinstance(metrics, dict) else {}
    fully = int(metrics.get("fully_inspected") or 0)
    partial = int(metrics.get("partially_inspected") or 0)
    inspected = int(metrics.get("inspected") or (fully + partial))
    if not fully and not partial and inspected:
        fully = inspected
    return {
        "inspected": inspected,
        "fully_inspected": fully,
        "partially_inspected": partial,
        "skipped": int(metrics.get("skipped") or 0),
        "skip_breakdown": dict(metrics.get("skip_breakdown") or {}),
        "partial_breakdown": dict(metrics.get("partial_breakdown") or {}),
    }


def source_facts(reader, db, project, tree, records, token):
    jobs = list(tree.items())
    for entry in records.values():
        for change in entry["changes"]:
            if PurePosixPath(change["path"]).name in MANIFESTS:
                jobs.extend((change["path"], change[k]) for k in ("old", "new") if change[k].strip("0"))
    pending, facts = {}, {}
    for path, blob in dict.fromkeys(jobs):
        analyzer = parser(path)
        key = cache.digest(snapshots.FORMAT, blob, analyzer.__name__ if analyzer else "inventory")
        fact = cache.get(db, project, key)
        if fact is None:
            pending.setdefault(blob, {})[path] = key
        else:
            facts[path, blob] = fact
    values = []
    for blob, data in reader.blobs(pending):
        parsed = {}
        for path, key in pending[blob].items():
            reader.check()
            if key not in parsed:
                parsed[key] = analyze(path, data)
                values.append((key, parsed[key]))
            fact = parsed[key]
            facts[path, blob] = fact
        if len(values) >= 100:
            cache.save(db, project, values, token)
            values.clear()
    cache.save(db, project, values, token)
    for path, blob in jobs:
        fact = facts.setdefault((path, blob), {"limitation": "Blob unavailable"})
        if "limitation" in fact:
            reader.gaps.add(fact["limitation"])

    # Partition tree files into disjoint categories:
    # - fully_inspected: decoded & parsed with no limitation
    # - partially_inspected: decoded & produced usable facts ("sha256" present) with a bounded limitation
    # - skipped (unparsed): not analyzed (binary, encoding/line limit, malformed, unavailable)
    fully_inspected = 0
    partially_inspected = 0
    unparsed_skipped = 0
    skip_breakdown = reader.metrics["skip_breakdown"]
    partial_breakdown = reader.metrics["partial_breakdown"]
    skip_categories = {
        "Binary file": "binary",
        "Encoding or line limit": "encoding_or_line_limit",
        "Unsupported or malformed source": "malformed",
        "Blob unavailable": "unavailable",
    }
    for path, blob in tree.items():
        fact = facts[path, blob]
        limitation = fact.get("limitation")
        if not limitation:
            fully_inspected += 1
        elif "sha256" in fact:
            partially_inspected += 1
            has_truncated = bool(fact.get("truncated_imports") or fact.get("truncated_relative_imports"))
            has_rejected = bool(fact.get("rejected_imports") or fact.get("rejected_relative_imports"))
            has_filtered_deps = bool(fact.get("filtered_dependencies"))
            has_filtered_cfg = bool(fact.get("filtered_config_keys"))
            has_truncated_cfg = bool(fact.get("truncated_config_keys"))
            if has_truncated and has_rejected:
                reason = "import_limit_and_rejected"
            elif has_truncated:
                reason = "import_limit"
            elif has_rejected:
                reason = "rejected_import"
            elif has_filtered_deps:
                reason = "filtered_dependencies"
            elif has_filtered_cfg:
                reason = "filtered_config_keys"
            elif has_truncated_cfg:
                reason = "truncated_config_keys"
            else:
                reason = "other"
            partial_breakdown[reason] = partial_breakdown.get(reason, 0) + 1
        else:
            unparsed_skipped += 1
            category = reader.blob_skips.get(blob, skip_categories.get(limitation, "other"))
            skip_breakdown[category] = skip_breakdown.get(category, 0) + 1

    reader.metrics["fully_inspected"] = fully_inspected
    reader.metrics["partially_inspected"] = partially_inspected
    reader.metrics["inspected"] = fully_inspected + partially_inspected
    reader.metrics["skipped"] += unparsed_skipped
    return facts


def history_coverage(records, tree, facts):
    """History counts use change records and distinct non-HEAD manifest versions."""
    return {
        "skipped_changes": sum(record["skipped_changes"] for record in records.values()),
        "truncated_changes": sum(record["total"] - len(record["changes"]) for record in records.values()),
        "limited_manifest_versions": sum(
            tree.get(path) != blob and "limitation" in fact for (path, blob), fact in facts.items()
        ),
    }


def scan(memory, *, cancel=None, **kwargs):
    config = options(**kwargs)
    checkout, slot, branch = context(memory)
    if not checkout:
        raise ScanError("No commits yet. Create a commit before scanning.")
    head = checkout.commit
    reader = Reader(checkout.root, cancel)
    reader.check()
    with cache.lease(memory) as (db, project, token):
        listing = window(reader, head, config["limit"])
        shallow = reader.git("rev-parse", "--is-shallow-repository").strip() == b"true"
        signature = cache.digest(snapshots.FORMAT, config, listing, shallow)
        last = cache.previous(db, project, slot)

        def validate():
            reader.check()
            if context(memory)[:2] != (checkout, slot):
                raise ScanError("HEAD changed. Refresh the scan.")

        if signature == last.get("signature"):
            validate()
            stored_coverage = last.get("coverage") or snapshot_coverage(last.get("metrics"))
            return dict(last, cached=True, metrics=reader.metrics, coverage=stored_coverage, branch=branch)
        prefix, exclude = config["prefix"], config["exclude"]
        records = records_for(reader, db, project, listing, prefix, exclude, shallow, token)
        tree = reader.tree(head, prefix, config["quick"], exclude)
        facts = source_facts(reader, db, project, tree, records, token)
        manifests = {
            k: set(v["dependencies"])
            for k, v in facts.items()
            if "dependencies" in v and not v.get("filtered_dependencies")
        }
        manifest_details = {
            k: v["dependency_details"]
            for k, v in facts.items()
            if "dependency_details" in v and not v.get("filtered_dependencies")
        }
        manifest_config_keys = {
            k: set(v["config_keys"])
            for k, v in facts.items()
            if "config_keys" in v
        }
        manifest_config_complete = {
            k: not bool(v.get("truncated_config_keys") or v.get("filtered_config_keys"))
            for k, v in facts.items()
            if "config_keys" in v
        }
        rows = {}

        def emit(kind, path, title, commit=None, basis="observed", **data):
            reader.check()
            if len(rows) >= 25000:
                reader.gaps.add("Finding limit")
                return
            if commit and path in tree and kind in ("dependency", "config_key", "revert", "fix"):
                data["head_sha256"] = facts[path, tree[path]].get("sha256")
            stable = {k: v for k, v in data.items() if k not in ("head_sha256", "in_head_manifest")}
            key = cache.digest(cache.VERSION, project, kind, path, title, commit, stable)[:24]
            rows[key] = dict(
                id=key,
                kind=kind,
                path=path,
                title=title,
                commit=commit or head,
                freshness="historical" if commit else "current",
                basis=basis,
                rule=f"{kind}/v{cache.VERSION}",
                **data,
            )

        code_map(tree, facts, emit, manifests)
        emit_graph(tree, facts, emit)
        excluded = timeline(
            records,
            manifests,
            tree,
            emit,
            reader.gaps,
            shallow,
            manifest_details=manifest_details,
            manifest_config_keys=manifest_config_keys,
            manifest_config_complete=manifest_config_complete,
        )
        if shallow:
            reader.gaps.add("Shallow history")
        roots = {r["package"] for r in rows.values() if r["kind"] == "package"}
        for row in rows.values():
            if row["path"] and "package" not in row:
                row["package"] = nearest(row["path"], roots)
        chains = lineage.build(tree, records, shallow)
        summary = dict(
            format=snapshots.FORMAT,
            head=head,
            branch=branch,
            commits=len(listing),
            signature=signature,
            config=config,
            gaps=sorted(reader.gaps),
            excluded_bulk=excluded,
            scanned=int(time()),
            count=len(rows),
            cached=False,
            metrics=reader.metrics,
            coverage=snapshot_coverage(reader.metrics),
            history_coverage=history_coverage(records, tree, facts),
            state="partial" if reader.gaps else "current",
        )
        validate()
        cache.publish(db, project, token, slot, summary, rows, validate, chains)
        return summary
