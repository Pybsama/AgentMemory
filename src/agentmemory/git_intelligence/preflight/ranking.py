"""Preserve full citations and count every omitted record."""

import copy
import json
from collections import Counter

from ..._mcp.context_budget import measurement

_GUARDRAIL_PRIORITY = {"violation": -6, "review_required": -5, "unknown": -3, "info": -1}
_RISK_PRIORITY = {"high": -4, "unknown": -3, "medium": -2, "low": -1}
_IMPACT_PRIORITY = {"unknown": -3, "partial": -2, "complete": -1}
_KIND_PRIORITY = {
    "decision": 1,
    "diff_dependency": 1,
    "error": 2,
    "revert": 3,
    "inverse": 3,
    "cycle": 3,
    "decision_lineage": 4,
    "diff_change": 4,
    "manifest": 4,
    "package_context": 4,
    "dependent": 5,
    "related_test": 5,
    "test": 5,
    "ci": 5,
    "package": 5,
    "pair": 6,
    "rename": 4,
    "hotspot": 7,
    "package_edge": 5,
    "recent": 7,
    "missing": 4,
}


def _priority_detail(row):
    kind = row["kind"]
    if kind == "guardrail":
        raw_outcome = row.get("outcome")
        outcome = raw_outcome if raw_outcome in _GUARDRAIL_PRIORITY else "info"
        tier = _GUARDRAIL_PRIORITY[outcome]
        return tier, {
            "priority_tier": tier,
            "guardrail_outcome": outcome,
            "reason": f"guardrail:{outcome}",
        }
    if kind == "reintroduced_change":
        return -5, {"priority_tier": -5, "reason": "reintroduced_change"}
    if kind == "risk":
        level = row["level"]
        tier = _RISK_PRIORITY[level]
        return tier, {"priority_tier": tier, "risk_level": level, "reason": f"risk:{level}"}
    if kind == "decision_impact":
        coverage = row.get("coverage", "unknown")
        tier = _IMPACT_PRIORITY.get(coverage, -3)
        return tier, {"priority_tier": tier, "coverage": coverage, "reason": f"decision_impact:{coverage}"}
    if row.get("status") == "needs_review":
        return 0, {"priority_tier": 0, "review_status": "needs_review", "reason": "needs_review"}
    tier = _KIND_PRIORITY.get(kind, 8)
    return tier, {"priority_tier": tier, "reason": f"kind:{kind}"}


def priority(row):
    return _priority_detail(row)[0]


def _build_explanation(
    *,
    budget,
    included_count,
    kept_tiers,
    omitted_tiers,
    omitted_kinds,
    excluded_changes=0,
    truncated_files=0,
    compact=False,
    include_omitted_tier_range=True,
):
    active_kept = [tier for tier, count in kept_tiers.items() if count > 0]
    active_omitted = [tier for tier, count in omitted_tiers.items() if count > 0]
    omitted_count = sum(count for count in omitted_kinds.values() if count > 0)
    explanation = {
        "budget_bytes": budget,
        "included_count": included_count,
        "omitted_count": omitted_count,
    }
    if active_kept:
        explanation["included_tier_range"] = [min(active_kept), max(active_kept)]
    if active_omitted:
        explanation["omission_boundary_tier"] = min(active_omitted)
        if not compact and include_omitted_tier_range:
            explanation["omitted_tier_range"] = [min(active_omitted), max(active_omitted)]
    explanation["omitted_by_reason"] = {"byte_budget": omitted_count} if omitted_count else {}
    if compact:
        explanation["explanation_truncated"] = True
    else:
        explanation["omitted_by_kind"] = {
            kind: omitted_kinds[kind] for kind in sorted(omitted_kinds) if omitted_kinds[kind] > 0
        }
    if excluded_changes:
        explanation["excluded_by_policy_count"] = excluded_changes
    if truncated_files:
        explanation["truncated_files_count"] = truncated_files
    return explanation


def size(data):
    return len(json.dumps(data, ensure_ascii=False, indent=2).encode())


def _indented_bytes(item, spaces=4):
    """Exact UTF-8 byte length of one JSON element indented by `spaces`."""
    text = json.dumps(item, ensure_ascii=False, indent=2)
    return len(text.encode()) + spaces * (text.count("\n") + 1)


def _item_bytes(item):
    """Exact UTF-8 byte length of one item indented by 4 spaces inside `items`."""
    return _indented_bytes(item, 4)


def _compact_gaps(report, compact_label="Limited coverage."):
    """Replace verbose gaps list with a compact notice while preserving omitted gap count."""
    orig_gaps = report.get("gaps")
    if not isinstance(orig_gaps, list) or not orig_gaps or report.get("gaps_truncated"):
        return False
    candidate = dict(
        report,
        gaps=[compact_label],
        gaps_truncated=True,
        omitted_gaps=len(orig_gaps),
    )
    if size(candidate) < size(report):
        report["gaps"] = [compact_label]
        report["gaps_truncated"] = True
        report["omitted_gaps"] = len(orig_gaps)
        return True
    return False


def _budget_manifest_issues(report, target_bytes):
    """Independently pack diff_coverage.manifest_issues in O(M) while keeping aggregate coverage."""
    dc = report.get("diff_coverage")
    if not isinstance(dc, dict):
        return
    orig_issues = dc.get("manifest_issues")
    if not isinstance(orig_issues, list) or not orig_issues:
        return
    total = len(orig_issues)
    issue_costs = [_indented_bytes(issue, 6) for issue in orig_issues]

    # Measure zero-issues coverage skeleton with aggregate count and omitted_manifest_issues.
    base_dc = {k: v for k, v in dc.items() if k != "manifest_issues"}
    base_dc["manifest_issue_count"] = total
    base_dc["omitted_manifest_issues"] = total
    probe = dict(report, diff_coverage=base_dc)
    if size(probe) > target_bytes:
        report["diff_coverage"] = base_dc
        return

    # Pack as many manifest_issues as fit incrementally in O(M).
    with_empty = dict(base_dc, manifest_issues=[])
    probe_empty = dict(report, diff_coverage=with_empty)
    current = size(probe_empty)
    kept = []
    omitted_issues = total
    for issue, cost in zip(orig_issues, issue_costs):
        next_omitted = omitted_issues - 1
        if next_omitted == 0:
            # Dropping omitted_manifest_issues frees one key line; measure exact final size once.
            full_dc = dict(base_dc, manifest_issues=[*kept, issue])
            full_dc.pop("omitted_manifest_issues", None)
            if size(dict(report, diff_coverage=full_dc)) <= target_bytes:
                report["diff_coverage"] = full_dc
                return
            break
        elem_delta = cost + (6 if not kept else 2)
        omitted_delta = len(str(next_omitted)) - len(str(omitted_issues))
        if current + elem_delta + omitted_delta <= target_bytes:
            kept.append(issue)
            omitted_issues = next_omitted
            current += elem_delta + omitted_delta
        else:
            break

    final_dc = dict(base_dc, omitted_manifest_issues=omitted_issues)
    if kept:
        final_dc["manifest_issues"] = kept
    report["diff_coverage"] = final_dc


def _enforce_envelope_budget(report, budget):
    """Guarantee an empty-items envelope fits inside `budget` without erasing incomplete status."""
    if size(report) <= budget:
        return

    report.pop("scope", None)
    report.pop("inventory", None)
    if size(report) <= budget:
        return

    _compact_gaps(report)
    if size(report) <= budget:
        return

    # Compact manifest_issues independently first while preserving aggregate counts & reasons.
    _budget_manifest_issues(report, budget)
    if size(report) <= budget:
        return

    # Compact redundant diff summary aliases without losing excluded/truncated/unavailable markers.
    if isinstance(report.get("diff"), dict):
        compact_diff = dict(report["diff"])
        for redundant in ("changed_files", "total_changed", "eligible_changes", "inspected_changes"):
            compact_diff.pop(redundant, None)
        if compact_diff.get("manifest_analysis") == "complete":
            compact_diff.pop("manifest_analysis", None)
        report["diff"] = compact_diff
        if size(report) <= budget:
            return

    # If diff_coverage.reasons itself is huge, keep the prefix that fits and mark reasons_truncated.
    dc = report.get("diff_coverage")
    if isinstance(dc, dict):
        dc.pop("manifest_issues", None)
        reasons = dc.get("reasons")
        if isinstance(reasons, list) and len(reasons) > 1 and size(report) > budget:
            kept_reasons = []
            for reason in reasons:
                trial_dc = dict(dc, reasons=[*kept_reasons, reason], reasons_truncated=True)
                if size(dict(report, diff_coverage=trial_dc)) <= budget:
                    kept_reasons.append(reason)
                else:
                    break
            dc["reasons"] = kept_reasons
            dc["reasons_truncated"] = True
            dc["omitted_reasons"] = len(reasons) - len(kept_reasons)
            if size(report) <= budget:
                return

    # Shorten warning / message deterministically if pathological strings overflow the budget.
    if "warning" in report and size(report) > budget:
        report["warning"] = "Untrusted repository data."
        if size(report) <= budget:
            return

    if isinstance(report.get("message"), str) and size(report) > budget:
        msg = report["message"]
        if len(msg) > 80:
            report["message"] = msg[:77] + "..."
        if size(report) <= budget:
            return

    exp = report.get("explanation")
    if isinstance(exp, dict) and size(report) > budget:
        exp.pop("omitted_tier_range", None)
        if size(report) <= budget:
            return
        exp.pop("omitted_by_kind", None)
        exp["explanation_truncated"] = True
        if size(report) <= budget:
            return

    if size(report) <= budget:
        return

    # Ultimate deterministic minimal envelope preserving state, incomplete coverage, and omission counts.
    minimal = {
        "state": report.get("state", "unknown"),
        "head": report.get("head", ""),
        "items": [],
        "omitted": report.get("omitted", 0),
        "budget_truncated": True,
    }
    if report.get("gaps"):
        minimal["gaps"] = ["Limited coverage."]
        if report.get("omitted_gaps"):
            minimal["gaps_truncated"] = True
            minimal["omitted_gaps"] = report["omitted_gaps"]
    if isinstance(report.get("diff"), dict):
        compact = {"target": report["diff"].get("target", "")}
        if report["diff"].get("excluded_changes"):
            compact["excluded_changes"] = report["diff"]["excluded_changes"]
        if report["diff"].get("truncated_files"):
            compact["truncated_files"] = report["diff"]["truncated_files"]
        minimal["diff"] = compact
    if isinstance(report.get("diff_coverage"), dict):
        dc = report["diff_coverage"]
        compact_dc = {
            "complete": bool(dc.get("complete", False)),
            "manifest_analysis": dc.get("manifest_analysis", "unavailable"),
        }
        if dc.get("manifest_issue_count"):
            compact_dc["manifest_issue_count"] = dc["manifest_issue_count"]
        if dc.get("omitted_manifest_issues"):
            compact_dc["omitted_manifest_issues"] = dc["omitted_manifest_issues"]
        if dc.get("reasons"):
            compact_dc["reasons"] = list(dc["reasons"])[:3]
        minimal["diff_coverage"] = compact_dc
    if isinstance(report.get("explanation"), dict):
        exp = report["explanation"]
        compact_exp = {
            "budget_bytes": exp.get("budget_bytes"),
            "included_count": exp.get("included_count", 0),
            "omitted_count": exp.get("omitted_count", 0),
            "omitted_by_reason": exp.get("omitted_by_reason", {}),
            "explanation_truncated": True,
        }
        if "omission_boundary_tier" in exp:
            compact_exp["omission_boundary_tier"] = exp["omission_boundary_tier"]
        if exp.get("excluded_by_policy_count"):
            compact_exp["excluded_by_policy_count"] = exp["excluded_by_policy_count"]
        if exp.get("truncated_files_count"):
            compact_exp["truncated_files_count"] = exp["truncated_files_count"]
        if size(dict(minimal, explanation=compact_exp)) <= budget:
            minimal["explanation"] = compact_exp
    report.clear()
    report.update(minimal)


def _compact_envelope_for_first(report, budget, overflows, first_delta):
    if overflows(report):
        report.pop("scope", None)
    if (
        overflows(report)
        and isinstance(report.get("diff_coverage"), dict)
        and report["diff_coverage"].get("complete") is True
    ):
        report.pop("diff_coverage", None)
    if overflows(report) and isinstance(report.get("diff"), dict):
        compact_diff = dict(report["diff"])
        for redundant in (
            "changed_files",
            "total_changed",
            "eligible_changes",
            "inspected_changes",
            "detected_changes",
        ):
            compact_diff.pop(redundant, None)
        if compact_diff.get("manifest_analysis") == "complete" or (
            isinstance(report.get("diff_coverage"), dict) and "manifest_analysis" in report["diff_coverage"]
        ):
            compact_diff.pop("manifest_analysis", None)
        report["diff"] = compact_diff
    if overflows(report):
        _compact_gaps(report)
    if overflows(report) and isinstance(report.get("warning"), str):
        short_warning = "Untrusted repository data."
        if len(report["warning"]) > len(short_warning):
            report["warning"] = short_warning
    if overflows(report) and isinstance(report.get("diff_coverage"), dict):
        # Reserve space for the highest-priority finding when feasible while still packing manifest issues.
        dc = report["diff_coverage"]
        if dc.get("manifest_issues"):
            zero_dc = {k: v for k, v in dc.items() if k != "manifest_issues"}
            zero_dc["manifest_issue_count"] = len(dc["manifest_issues"])
            zero_dc["omitted_manifest_issues"] = len(dc["manifest_issues"])
            zero_env = size(dict(report, diff_coverage=zero_dc))
            delta = first_delta(report)
            target = budget - delta if zero_env + delta <= budget else budget
            _budget_manifest_issues(report, target)


def _fit_explained(data, budget, rows):
    base_data = {key: value for key, value in data.items() if key != "explanation"}
    diff_meta = base_data.get("diff") if isinstance(base_data.get("diff"), dict) else {}
    excluded_changes = int(diff_meta.get("excluded_changes") or 0)
    truncated_files = int(diff_meta.get("truncated_files") or 0)

    row_tiers = []
    for row in rows:
        row.pop("explain", None)
        tier, detail = _priority_detail(row)
        row["explain"] = detail
        row_tiers.append(tier)

    if budget is None:
        explanation = _build_explanation(
            budget=None,
            included_count=len(rows),
            kept_tiers=Counter(row_tiers),
            omitted_tiers=Counter(),
            omitted_kinds=Counter(),
            excluded_changes=excluded_changes,
            truncated_files=truncated_files,
        )
        return dict(base_data, items=rows, omitted=0, explanation=explanation)

    full_explanation = _build_explanation(
        budget=budget,
        included_count=len(rows),
        kept_tiers=Counter(row_tiers),
        omitted_tiers=Counter(),
        omitted_kinds=Counter(),
        excluded_changes=excluded_changes,
        truncated_files=truncated_files,
    )
    full_report = dict(base_data, items=rows, omitted=0, explanation=full_explanation)
    before = size(full_report)
    current = measurement.get()
    if current is not None:
        current.before_bytes = before
    if before <= budget:
        return full_report

    omitted_kinds = Counter(row["kind"] for row in rows)
    omitted_tiers = Counter(row_tiers)
    kept_tiers: Counter[int] = Counter()
    report = copy.deepcopy(dict(base_data, items=[], omitted=len(rows)))
    report["explanation"] = _build_explanation(
        budget=budget,
        included_count=0,
        kept_tiers=kept_tiers,
        omitted_tiers=omitted_tiers,
        omitted_kinds=omitted_kinds,
        excluded_changes=excluded_changes,
        truncated_files=truncated_files,
    )

    if rows:
        first_omitted_kinds = Counter(omitted_kinds)
        first_omitted_kinds[rows[0]["kind"]] -= 1
        first_omitted_tiers = Counter(omitted_tiers)
        first_omitted_tiers[row_tiers[0]] -= 1
        first_explanation = _build_explanation(
            budget=budget,
            included_count=1,
            kept_tiers=Counter([row_tiers[0]]),
            omitted_tiers=first_omitted_tiers,
            omitted_kinds=first_omitted_kinds,
            excluded_changes=excluded_changes,
            truncated_files=truncated_files,
        )

        def _first_overflows(target_report):
            return (
                size(
                    dict(
                        target_report,
                        items=[rows[0]],
                        omitted=len(rows) - 1,
                        explanation=first_explanation,
                    )
                )
                > budget
            )

        _compact_envelope_for_first(
            report,
            budget,
            _first_overflows,
            lambda target_report: max(
                0,
                size(
                    dict(
                        target_report,
                        items=[rows[0]],
                        omitted=len(rows) - 1,
                        explanation=first_explanation,
                    )
                )
                - size(target_report),
            ),
        )

    _enforce_envelope_budget(report, budget)

    has_exp = isinstance(report.get("explanation"), dict)
    compact_exp = bool(has_exp and report["explanation"].get("explanation_truncated"))
    include_omitted_tier_range = bool(
        has_exp and not compact_exp and ("omitted_tier_range" in report["explanation"] or not omitted_tiers)
    )
    costs = [_item_bytes(item) for item in rows]
    current_size = size(report)
    for item, tier, cost in zip(rows, row_tiers, costs):
        if current_size + cost - 256 > budget:
            continue
        kind = item["kind"]
        omitted_kinds[kind] -= 1
        if omitted_kinds[kind] == 0:
            del omitted_kinds[kind]
        omitted_tiers[tier] -= 1
        if omitted_tiers[tier] == 0:
            del omitted_tiers[tier]
        kept_tiers[tier] += 1
        cand_items = [*report["items"], item]
        cand_omitted = report["omitted"] - 1
        trial = dict(report, items=cand_items, omitted=cand_omitted)
        if has_exp:
            trial["explanation"] = _build_explanation(
                budget=budget,
                included_count=len(cand_items),
                kept_tiers=kept_tiers,
                omitted_tiers=omitted_tiers,
                omitted_kinds=omitted_kinds,
                excluded_changes=excluded_changes,
                truncated_files=truncated_files,
                compact=compact_exp,
                include_omitted_tier_range=include_omitted_tier_range,
            )
        trial_size = size(trial)
        if trial_size <= budget:
            report["items"] = cand_items
            report["omitted"] = cand_omitted
            if has_exp:
                report["explanation"] = trial["explanation"]
            current_size = trial_size
        else:
            kept_tiers[tier] -= 1
            if kept_tiers[tier] == 0:
                del kept_tiers[tier]
            omitted_tiers[tier] += 1
            omitted_kinds[kind] += 1
    return report


def fit(data, budget, *, explain=False):
    # Budget-specific rows are copies: normalization below must never edit the
    # caller's items or their nested collections, and repeated calls on the
    # same input must stay deterministic.
    rows = sorted(copy.deepcopy(data["items"]), key=priority)
    if budget is None:
        if explain:
            return _fit_explained(data, None, rows)
        return dict(data, items=rows, omitted=0)
    if "inventory" in data:
        # Keep a sample of each category before long lists of tests or modules.
        seen = set()
        first, rest = [], []
        for row in rows:
            kind = row["kind"]
            (first if priority(row) < 3 or kind not in seen else rest).append(row)
            seen.add(kind)
        rows = first + rest
    for row in rows:
        if row["kind"] == "decision":
            # Manual link bookkeeping is for the editor. Keep each citation once.
            row.pop("manual_commits", None)
            row["commits"] = [oid for oid in row["commits"] if oid != row.get("git_commit")]
            for field in ("commits", "files", "error_ids"):
                if not row.get(field):
                    row.pop(field, None)
        if row.get("previous") == row.get("path"):
            row.pop("previous", None)
    if explain:
        return _fit_explained(data, budget, rows)
    costs = [_item_bytes(item) for item in rows]
    before = size(dict(data, items=[], omitted=0))
    if costs:
        before += 4 + costs[0] + sum(2 + cost for cost in costs[1:])
    current = measurement.get()
    if current is not None:
        # Baseline is the full normalized report before budget omissions,
        # with omitted=0 and full original metadata. Linear: every record is
        # serialized once above.
        current.before_bytes = before

    # Exact fast path: if the full uncompacted report fits, return it untouched.
    if before <= budget:
        return dict(data, items=rows, omitted=0)

    report = copy.deepcopy(dict(data, items=[], omitted=len(rows)))

    if rows:
        first_delta = costs[0] + 4 + len(str(len(rows) - 1)) - len(str(len(rows)))
        _compact_envelope_for_first(
            report, budget, lambda target_report: size(target_report) + first_delta > budget, lambda _: first_delta
        )

    _enforce_envelope_budget(report, budget)

    current_size = size(report)
    for item, cost in zip(rows, costs):
        # Exact growth of the pretty-printed report if this record is kept,
        # including the omitted counter shrinking across a digit boundary
        # (for example 10 -> 9 frees one byte).
        delta = cost + (4 if not report["items"] else 2)
        delta += len(str(report["omitted"] - 1)) - len(str(report["omitted"]))
        if current_size + delta <= budget:
            report["items"].append(item)
            report["omitted"] -= 1
            current_size += delta
    return report
