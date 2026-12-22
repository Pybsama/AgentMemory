"""Targeted unit and integration tests for #121: read-only historical decision impact summary."""

import asyncio
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters
from test_git_discovery import commit, git
from test_git_discovery import project as project
from typer.testing import CliRunner

from agentmemory._mcp.launch import server_args
from agentmemory.cli import app
from agentmemory.dashboard.data import Dashboard
from agentmemory.database.store import find_git_project_id
from agentmemory.error_memory import save_error
from agentmemory.evidence import capture_evidence
from agentmemory.git_intelligence.decision_links.service import change
from agentmemory.git_intelligence.preflight.service import analyze
from agentmemory.git_intelligence.reader import ScanError
from agentmemory.git_intelligence.service import report, review, scan
from agentmemory.project import resolve_git_project
from agentmemory.storage import add_decision


def _by_kind(payload: dict, kind: str) -> list[dict]:
    return [item for item in payload["items"] if item["kind"] == kind]


def _impact_for(payload: dict, decision_id: int) -> dict:
    matches = [
        item
        for item in payload["items"]
        if item["kind"] == "decision_impact" and item["decision_id"] == decision_id
    ]
    assert len(matches) == 1, payload["items"]
    return matches[0]


def test_in_window_impact_activity_reversals_errors_cycles_and_read_only(project, monkeypatch):
    """In-window decision impact separates observed history from inferred signals without DB/Git writes."""
    root = project.directory
    (root / "auth.py").write_text("TOKEN = 1\n", encoding="utf-8")
    (root / "api.py").write_text("import auth\n", encoding="utf-8")
    (root / "unrelated.py").write_text("VALUE = 0\n", encoding="utf-8")
    c_init = commit(root, "feat: initialize auth and api")

    # Initial scan before a cycle exists -> becomes compatible git_previous_scan baseline after later scan.
    scan(project)

    with closing(sqlite3.connect(project.database)) as db, db:
        proj_id = find_git_project_id(db, project.scope)
        dec_id = add_decision(
            db,
            project_id=proj_id,
            title="Keep auth isolated",
            body="Do not couple auth to api.",
            evidence=capture_evidence(root, [Path("auth.py")]),
        )
        err_direct = save_error(db, proj_id, "Direct auth regression", "Check token expiry")
        err_path = save_error(db, proj_id, "Path auth timeout", "Retry on transient failure")
        err_other = save_error(db, proj_id, "Unrelated failure", "Ignore unrelated path")

    change(project, action="add", decision_id=dec_id, error_id=err_direct)
    change(project, action="add", error_id=err_path, file="auth.py")
    change(project, action="add", error_id=err_other, file="unrelated.py")

    # Zero post-decision commits at HEAD must report genuine zeros with complete coverage.
    at_head = analyze(project, "decisions", decision_id=dec_id, include_impact=True)
    head_impact = _impact_for(at_head, dec_id)
    assert head_impact["coverage"] == "complete"
    assert head_impact["gaps"] == []
    assert head_impact["decision_commit"] == c_init
    assert head_impact["observed"]["commits"] == 0
    assert head_impact["observed"]["fixes"] == 0
    assert head_impact["observed"]["reverts"] == 0
    assert head_impact["observed"]["churn"] == 0
    assert head_impact["observed"]["errors"] == 2
    assert head_impact["inferred"]["possible_inversions"] == 0
    assert head_impact["inferred"]["dependents"] == 1
    assert head_impact["inferred"]["cycles"] == 0
    assert head_impact["inferred"]["new_cycles"] is None  # No previous scan baseline yet.

    # Post-decision commits: fix -> feature (then explicit revert) -> inferred inversion -> cycle introduced.
    (root / "auth.py").write_text("TOKEN = 2\n", encoding="utf-8")
    c_fix = commit(root, "fix: guard auth token")

    (root / "auth.py").write_text("TOKEN = 3\nEXTRA = True\n", encoding="utf-8")
    c_feat = commit(root, "feat: add extra auth flag")

    git(root, "revert", "--no-edit", c_feat)
    c_revert = git(root, "rev-parse", "HEAD")

    # Introduce an inferred inverse (non-revert subject restoring prior blob) plus a new cycle auth <-> api.
    (root / "auth.py").write_text("import api\nTOKEN = 2\n", encoding="utf-8")
    c_cycle = commit(root, "feat: auth calls api")
    (root / "auth.py").write_text("TOKEN = 2\n", encoding="utf-8")
    c_inverse = commit(root, "Drop api import temporarily")
    (root / "auth.py").write_text("import api\nTOKEN = 2\n", encoding="utf-8")
    commit(root, "Restore api import for cycle")

    # Second scan with matching scope rotates the first scan into git_previous_scan.
    scan(project)

    # Preserve exact default behavior when include_impact=False.
    plain = analyze(project, "decisions", decision_id=dec_id)
    assert [item["kind"] for item in plain["items"]] == ["decision"]
    assert plain["items"][0]["status"] == "needs_review"
    assert "body" not in plain["items"][0]

    # Measure read-only SQLite guarantee (raw bytes unchanged) and CLI --impact --json output.
    db_before = project.database.read_bytes()
    head_before = git(root, "rev-parse", "HEAD")
    monkeypatch.chdir(root)
    cli_res = CliRunner().invoke(
        app,
        [
            "git",
            "decisions",
            "--decision-id",
            str(dec_id),
            "--impact",
            "--db",
            str(project.database),
            "--json",
        ],
    )
    assert cli_res.exit_code == 0, cli_res.output
    assert project.database.read_bytes() == db_before
    assert git(root, "rev-parse", "HEAD") == head_before

    payload = json.loads(cli_res.stdout)
    assert payload["state"] == "current"
    imp = _impact_for(payload, dec_id)
    assert imp["decision_commit"] == c_init
    assert imp["decision_status"] == "needs_review"
    assert imp["coverage"] == "complete"
    assert imp["gaps"] == []

    # Observed counts strictly separate from inferred possible inversions.
    obs = imp["observed"]
    assert obs["commits"] == 6
    assert obs["fixes"] == 1
    assert obs["reverts"] == 1
    assert obs["renames"] == 0
    assert obs["deletions"] == 0
    assert obs["added"] > 0 and obs["removed"] > 0
    assert obs["churn"] == obs["added"] + obs["removed"]
    assert obs["errors"] == 2

    inf = imp["inferred"]
    assert inf["possible_inversions"] >= 1
    assert inf["architecture"] == "complete"
    assert inf["dependents"] == 1
    assert inf["cycles"] == 1
    assert inf["new_cycles"] == 1

    # Stale decision advice remains withheld.
    assert "Do not couple auth to api." not in cli_res.stdout

    # Supporting detail items keep observed, inferred, and confirmed bases separated.
    error_items = _by_kind(payload, "error")
    assert {e["error_id"] for e in error_items} == {err_direct, err_path}
    assert all(e["basis"] == "confirmed" for e in error_items)

    revert_items = _by_kind(payload, "revert")
    assert any(r["commit"] == c_revert and r["basis"] == "observed" for r in revert_items)
    fix_items = _by_kind(payload, "fix")
    assert [f["commit"] for f in fix_items] == [c_fix]
    assert all(f["basis"] == "observed" for f in fix_items)

    inverse_items = _by_kind(payload, "inverse")
    assert any(i["commit"] == c_inverse and i["basis"] == "inferred" for i in inverse_items)
    assert all(i["basis"] == "inferred" for i in inverse_items)

    dependents = _by_kind(payload, "dependent")
    assert any(d["path"] == "api.py" and d["target"] == "auth.py" for d in dependents)
    cycles = _by_kind(payload, "cycle")
    assert len(cycles) == 1
    assert set(cycles[0]["nodes"]) == {"api.py", "auth.py"}
    assert cycles[0]["newly_observed"] is True
    assert c_cycle in {e["commit"] for e in cycles[0].get("edges", [])} or cycles[0]["commit"]

    # After a third scan with the same cycle still present, new_cycles drops to 0.
    (root / "unrelated.py").write_text("VALUE = 1\n", encoding="utf-8")
    commit(root, "chore: touch unrelated file")
    scan(project)
    third = analyze(project, "decisions", decision_id=dec_id, include_impact=True)
    third_imp = _impact_for(third, dec_id)
    assert third_imp["inferred"]["cycles"] == 1
    assert third_imp["inferred"]["new_cycles"] == 0


def test_out_of_window_no_git_evidence_shallow_quick_and_stale(project, tmp_path):
    """Missing evidence, out-of-window commits, and shallow/quick/merge history report explicit unknown/partial coverage."""
    root = project.directory
    (root / "service.py").write_text("V = 1\n", encoding="utf-8")
    c1 = commit(root, "feat: create service")
    scan(project)

    with closing(sqlite3.connect(project.database)) as db, db:
        proj_id = find_git_project_id(db, project.scope)
        dec_ev = add_decision(
            db,
            project_id=proj_id,
            title="Service v1",
            body="Initial contract",
            evidence=capture_evidence(root, [Path("service.py")]),
        )
        dec_no_ev = add_decision(
            db,
            project_id=proj_id,
            title="General policy",
            body="No git files attached",
            evidence=None,
        )
        err_id = save_error(db, proj_id, "Policy violation", "Document rationale")
    change(project, action="add", decision_id=dec_no_ev, error_id=err_id)

    # Advance 3 commits past c1.
    for idx in range(2, 5):
        (root / "service.py").write_text(f"V = {idx}\n", encoding="utf-8")
        commit(root, f"fix: update service {idx}")

    # Stale scan returns stale state without mutating DB.
    db_before = project.database.read_bytes()
    stale = analyze(project, "decisions", decision_id=dec_ev, include_impact=True)
    assert stale["state"] == "stale"
    assert stale["items"] == []
    assert project.database.read_bytes() == db_before

    # Scan with limit=3 covers commits 2..4, so c1 falls OUTSIDE the saved scan window.
    scan(project, limit=3)

    # 1. Decision without Git evidence explicitly reports unknown coverage (not zero impact).
    no_ev = analyze(project, "decisions", decision_id=dec_no_ev, include_impact=True)
    no_ev_imp = _impact_for(no_ev, dec_no_ev)
    assert no_ev_imp["coverage"] == "unknown"
    assert no_ev_imp["decision_commit"] is None
    assert any("No Git" in gap or "no Git" in gap for gap in no_ev_imp["gaps"])
    assert no_ev_imp["observed"]["commits"] is None
    assert no_ev_imp["observed"]["fixes"] is None
    assert no_ev_imp["observed"]["reverts"] is None
    assert no_ev_imp["observed"]["churn"] is None
    assert no_ev_imp["observed"]["errors"] == 1
    assert no_ev_imp["inferred"]["possible_inversions"] is None
    assert no_ev_imp["inferred"]["dependents"] is None

    # 2. Decision whose commit falls outside the saved scan window explicitly reports unknown (not 0).
    out_win = analyze(project, "decisions", decision_id=dec_ev, include_impact=True)
    out_imp = _impact_for(out_win, dec_ev)
    assert out_imp["coverage"] == "unknown"
    assert out_imp["decision_commit"] == c1
    assert any("scan window" in gap.lower() for gap in out_imp["gaps"])
    assert out_imp["observed"]["commits"] is None
    assert out_imp["observed"]["fixes"] is None
    assert out_imp["observed"]["reverts"] is None
    assert out_imp["observed"]["churn"] is None
    assert out_imp["inferred"]["possible_inversions"] is None

    # 3. Quick scan reaches c1 (4 <= 50) but explicitly marks partial coverage and unknown architecture.
    scan(project, quick=True)
    quick_res = analyze(project, "decisions", decision_id=dec_ev, include_impact=True)
    quick_imp = _impact_for(quick_res, dec_ev)
    assert quick_imp["coverage"] == "partial"
    assert any("quick" in gap.lower() for gap in quick_imp["gaps"])
    assert quick_imp["observed"]["commits"] == 3
    assert quick_imp["observed"]["fixes"] == 3
    assert quick_imp["inferred"]["architecture"] == "unknown"
    assert quick_imp["inferred"]["dependents"] is None

    # 4. Shallow clone: commit outside shallow depth -> unknown; commit inside shallow depth -> partial.
    shallow_dir = tmp_path / "shallow_repo"
    git(tmp_path, "clone", "--depth", "2", f"file://{root.as_posix()}", str(shallow_dir))
    shallow_proj = Dashboard(shallow_dir, resolve_git_project(shallow_dir), tmp_path / "shallow.db")
    c_shallow_prev = git(shallow_dir, "rev-parse", "HEAD~1")
    scan(shallow_proj)
    with closing(sqlite3.connect(shallow_proj.database)) as db, db:
        s_proj_id = find_git_project_id(db, shallow_proj.scope)
        s_out_id = add_decision(
            db,
            project_id=s_proj_id,
            title="Old decision",
            body="Predates shallow root",
            evidence=None,
        )
        s_in_id = add_decision(
            db,
            project_id=s_proj_id,
            title="Shallow in-window",
            body="At shallow root",
            evidence=None,
        )
    # Link c1 (outside shallow clone) directly via SQLite and c_shallow_prev (inside shallow clone).
    with closing(sqlite3.connect(shallow_proj.database)) as db, db:
        db.execute(
            "INSERT INTO decision_evidence (project_id, decision_id, revision_number, git_commit, sources) VALUES (?, ?, 0, ?, ?)",
            (s_proj_id, s_out_id, c1, json.dumps([["service.py", "0" * 64]])),
        )
        db.execute(
            "INSERT INTO decision_evidence (project_id, decision_id, revision_number, git_commit, sources) VALUES (?, ?, 0, ?, ?)",
            (s_proj_id, s_in_id, c_shallow_prev, json.dumps([["service.py", "0" * 64]])),
        )

    s_out = _impact_for(
        analyze(shallow_proj, "decisions", decision_id=s_out_id, include_impact=True), s_out_id
    )
    assert s_out["coverage"] == "unknown"
    assert "Shallow history" in s_out["gaps"]
    assert any("scan window" in g.lower() for g in s_out["gaps"])
    assert s_out["observed"]["commits"] is None

    s_in = _impact_for(
        analyze(shallow_proj, "decisions", decision_id=s_in_id, include_impact=True), s_in_id
    )
    assert s_in["coverage"] == "partial"
    assert "Shallow history" in s_in["gaps"]
    assert s_in["observed"]["commits"] == 1
    assert s_in["observed"]["fixes"] == 1


def test_rename_chain_and_stop_at_deleted_reused_path(project):
    """Exact rename chains are followed while deleted/reused paths never leak unrelated history."""
    root = project.directory
    (root / "auth.py").write_text("SESSION = 'v1'\n", encoding="utf-8")
    (root / "legacy.py").write_text("OLD = 1\n", encoding="utf-8")
    commit(root, "feat: add auth and legacy")
    scan(project)

    with closing(sqlite3.connect(project.database)) as db, db:
        proj_id = find_git_project_id(db, project.scope)
        dec_renamed = add_decision(
            db,
            project_id=proj_id,
            title="Auth session",
            body="Auth file moves twice",
            evidence=capture_evidence(root, [Path("auth.py")]),
        )
        dec_deleted = add_decision(
            db,
            project_id=proj_id,
            title="Legacy handler",
            body="Legacy file will be deleted and path reused",
            evidence=capture_evidence(root, [Path("legacy.py")]),
        )

    # Part A: multi-hop exact rename auth.py -> login.py -> session.py + post-rename fix + dependent + old path reuse.
    (root / "auth.py").write_text("SESSION = 'v2'\n", encoding="utf-8")
    c_pre_rename_fix = commit(root, "fix: patch auth before rename")
    (root / "auth.py").rename(root / "login.py")
    c_r1 = commit(root, "refactor: rename auth to login")
    (root / "login.py").write_text("SESSION = 'v3'\n", encoding="utf-8")
    c_mid_fix = commit(root, "fix: patch login")
    (root / "login.py").rename(root / "session.py")
    c_r2 = commit(root, "refactor: rename login to session")
    (root / "session.py").write_text("SESSION = 'v4'\n", encoding="utf-8")
    c_post_rename_fix = commit(root, "fix: patch session")
    (root / "consumer.py").write_text("import session\n", encoding="utf-8")
    commit(root, "feat: consumer imports session")

    # Reuse old path auth.py for an unrelated file with its own fix and dependent.
    (root / "auth.py").write_text("UNRELATED = 1\n", encoding="utf-8")
    commit(root, "feat: unrelated new auth module")
    (root / "auth.py").write_text("UNRELATED = 2\n", encoding="utf-8")
    c_reused_auth_fix = commit(root, "fix: unrelated fix on reused auth.py")
    (root / "unrelated_caller.py").write_text("import auth\n", encoding="utf-8")
    commit(root, "feat: unrelated caller imports new auth")

    # Part B: legacy.py gets 1 fix, then is deleted, then path legacy.py is reused with fixes + dependent + review error.
    (root / "legacy.py").write_text("OLD = 2\n", encoding="utf-8")
    c_legacy_fix = commit(root, "fix: final fix before legacy deletion")
    (root / "legacy.py").unlink()
    c_legacy_del = commit(root, "chore: remove legacy module")
    (root / "legacy.py").write_text("BRAND_NEW = 1\n", encoding="utf-8")
    commit(root, "feat: reuse legacy.py for brand new module")
    (root / "legacy.py").write_text("BRAND_NEW = 2\n", encoding="utf-8")
    c_reused_legacy_fix = commit(root, "fix: bug in brand new legacy.py")
    (root / "new_caller.py").write_text("import legacy\n", encoding="utf-8")
    commit(root, "feat: new caller imports reused legacy")

    scan(project)

    # Link a git_review error specifically to the post-reuse commit on legacy.py.
    reused_finding = next(
        row
        for row in report(project)["items"]
        if row.get("path") == "legacy.py" and row.get("commit") == c_reused_legacy_fix
    )
    review(project, reused_finding["id"], "error", "Reused legacy crash", "Only affects new module")

    # A manual link has no commit. The old path now names a different file.
    with closing(sqlite3.connect(project.database)) as db, db:
        path_error = save_error(db, proj_id, "New login failure", "Only on the replacement module")
    change(project, action="add", error_id=path_error, file="auth.py")
    change(project, action="add", error_id=path_error, file="legacy.py")

    # Verify Part A: renamed file tracks all 3 fixes + 2 renames and ignores reused auth.py.
    renamed_res = analyze(project, "decisions", decision_id=dec_renamed, include_impact=True)
    renamed_imp = _impact_for(renamed_res, dec_renamed)
    assert renamed_imp["coverage"] == "complete"
    assert renamed_imp["observed"]["fixes"] == 3
    assert renamed_imp["observed"]["renames"] == 2
    assert renamed_imp["observed"]["deletions"] == 0
    assert renamed_imp["observed"]["commits"] == 5
    assert renamed_imp["observed"]["reused_excluded"] == 1
    assert renamed_imp["observed"]["errors"] == 0
    assert renamed_imp["inferred"]["dependents"] == 1

    fix_commits = {row["commit"] for row in _by_kind(renamed_res, "fix")}
    assert fix_commits == {c_pre_rename_fix, c_mid_fix, c_post_rename_fix}
    assert c_reused_auth_fix not in fix_commits

    dependents = _by_kind(renamed_res, "dependent")
    assert [(d["path"], d["target"]) for d in dependents] == [("consumer.py", "session.py")]

    lineages = _by_kind(renamed_res, "decision_lineage")
    assert len(lineages) == 1
    assert lineages[0]["original_path"] == "auth.py"
    assert lineages[0]["current_path"] == "session.py"
    assert lineages[0]["status"] == "renamed"
    assert lineages[0]["path_reused"] is True
    assert [(h["previous_path"], h["path"], h["commit"]) for h in lineages[0]["lineage"]] == [
        ("auth.py", "login.py", c_r1),
        ("login.py", "session.py", c_r2),
    ]

    # Verify Part B: deleted file stops at c_legacy_del and excludes reused legacy.py history/error/dependent.
    deleted_res = analyze(project, "decisions", decision_id=dec_deleted, include_impact=True)
    deleted_imp = _impact_for(deleted_res, dec_deleted)
    assert deleted_imp["coverage"] == "complete"
    assert deleted_imp["observed"]["commits"] == 2  # c_legacy_fix + c_legacy_del only
    assert deleted_imp["observed"]["fixes"] == 1
    assert deleted_imp["observed"]["deletions"] == 1
    assert deleted_imp["observed"]["reused_excluded"] == 1
    assert deleted_imp["observed"]["errors"] == 0  # Error on post-reuse finding is NOT attributed.
    assert deleted_imp["inferred"]["architecture"] == "not_applicable"
    assert deleted_imp["inferred"]["dependents"] == 0

    del_fixes = {row["commit"] for row in _by_kind(deleted_res, "fix")}
    assert del_fixes == {c_legacy_fix}
    assert c_reused_legacy_fix not in del_fixes
    assert _by_kind(deleted_res, "dependent") == []
    assert _by_kind(deleted_res, "error") == []

    del_lineages = _by_kind(deleted_res, "decision_lineage")
    assert len(del_lineages) == 1
    assert del_lineages[0]["original_path"] == "legacy.py"
    assert del_lineages[0]["current_path"] is None
    assert del_lineages[0]["status"] == "deleted"
    assert del_lineages[0]["deleted_in_commit"] == c_legacy_del
    assert del_lineages[0]["path_reused"] is True


def test_cli_mcp_parity_unicode_byte_budgets_and_no_git_writes(project, tmp_path, monkeypatch):
    """CLI --byte-budget and MCP git_decisions match identically with non-ASCII data under 1,024-32,768 bytes."""
    root = project.directory
    uni_path = "café_模块.py"
    (root / uni_path).write_text("X = 'α'\n", encoding="utf-8")
    (root / "caller_日本語.py").write_text("import café_模块\n", encoding="utf-8")
    commit(root, "feat: add unicode module")
    scan(project)

    with closing(sqlite3.connect(project.database)) as db, db:
        proj_id = find_git_project_id(db, project.scope)
        dec_id = add_decision(
            db,
            project_id=proj_id,
            title="Unicode café decision",
            body="Preserve UTF-8 handling across modules.",
            evidence=capture_evidence(root, [Path(uni_path)]),
        )
        for idx in range(5):
            err_id = save_error(
                db,
                proj_id,
                f"Multibyte café issue {idx} — 日本語",
                f"Solution détails {idx} " + ("é" * 90),
            )
            db.execute(
                "INSERT INTO error_file_links VALUES (?, ?, ?)",
                (proj_id, err_id, uni_path),
            )

    for idx in range(3):
        (root / uni_path).write_text(f"X = 'α_{idx}'\n", encoding="utf-8")
        commit(root, f"fix: unicode fix {idx} — résumé")
    scan(project)

    monkeypatch.chdir(root)
    runner = CliRunner()
    db_before = project.database.read_bytes()

    unbudgeted = runner.invoke(
        app,
        ["git", "decisions", "--decision-id", str(dec_id), "--impact", "--db", str(project.database), "--json"],
    )
    assert unbudgeted.exit_code == 0, unbudgeted.output
    full_data = json.loads(unbudgeted.stdout)
    assert full_data["omitted"] == 0
    assert _impact_for(full_data, dec_id)["observed"]["fixes"] == 3

    cli_by_budget = {}
    for budget in (1024, 2048, 32768):
        res = runner.invoke(
            app,
            [
                "git",
                "decisions",
                "--decision-id",
                str(dec_id),
                "--impact",
                "--byte-budget",
                str(budget),
                "--db",
                str(project.database),
                "--json",
            ],
        )
        assert res.exit_code == 0, res.output
        cli_by_budget[budget] = json.loads(res.stdout)

    async def call_mcp():
        params = StdioServerParameters(
            command=sys.executable,
            args=server_args(root, project.database),
            cwd=tmp_path,
            env={"AGENTMEMORY_USAGE": "0"},
        )
        async with Client(params, read_timeout_seconds=20) as client:
            plain_mcp = await client.call_tool("git_decisions", {"decision_id": dec_id})
            imp_1024 = await client.call_tool(
                "git_decisions",
                {"decision_id": dec_id, "include_impact": True, "byte_budget": 1024},
            )
            imp_32768 = await client.call_tool(
                "git_decisions",
                {"decision_id": dec_id, "include_impact": True, "byte_budget": 32768},
            )
            return plain_mcp, imp_1024, imp_32768

    plain_mcp, imp_1024, imp_32768 = asyncio.run(call_mcp())
    assert not plain_mcp.is_error and not imp_1024.is_error and not imp_32768.is_error
    assert [i["kind"] for i in plain_mcp.structured_content["items"]] == ["decision"]

    for budget, mcp_reply in ((1024, imp_1024), (32768, imp_32768)):
        cli_data = cli_by_budget[budget]
        assert cli_data["items"] == mcp_reply.structured_content["items"]
        assert cli_data["omitted"] == mcp_reply.structured_content["omitted"]
        assert len(json.dumps(cli_data, ensure_ascii=False, indent=2).encode("utf-8")) <= budget
        wire_text = "".join(block.text for block in mcp_reply.content if block.type == "text")
        assert len(wire_text.encode("utf-8")) <= budget
        assert len(cli_data["items"]) + cli_data["omitted"] == len(full_data["items"])
        # Even at the tightest 1,024-byte budget, decision_impact stays first and intact.
        assert cli_data["items"][0]["kind"] == "decision_impact"

    assert cli_by_budget[1024]["omitted"] > 0
    assert cli_by_budget[32768]["omitted"] == 0
    assert project.database.read_bytes() == db_before

    # Invalid budgets rejected before touching SQLite; include_impact rejected on non-decisions modes.
    untouched = tmp_path / "untouched.sqlite3"
    for bad in ("1023", "32769"):
        res = runner.invoke(
            app,
            ["git", "decisions", "--impact", "--byte-budget", bad, "--db", str(untouched), "--json"],
        )
        assert res.exit_code != 0
        assert not untouched.exists()

    with pytest.raises(ScanError):
        analyze(project, "onboarding", include_impact=True)


def test_decision_impact_unit_zero_git_calls_and_merge_gap(monkeypatch):
    """Direct unit check: decision_impact computes purely from persisted rows/SQLite with zero Git calls."""
    from agentmemory.git_intelligence.preflight.decision_impact import summarize_decision_impact

    def _forbid_git(*args, **kwargs):
        raise AssertionError("decision_impact must never invoke Git")

    monkeypatch.setattr("agentmemory.project.run_git", _forbid_git)

    # In-memory SQLite with persisted git_lineage, decision_evidence, error_memory, error_file_links.
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE git_lineage (project TEXT, checkout TEXT, path TEXT, item TEXT NOT NULL)")
    db.execute(
        "CREATE TABLE decision_evidence (project_id TEXT, decision_id INTEGER, revision_number INTEGER, git_commit TEXT, sources TEXT)"
    )
    db.execute("CREATE TABLE error_memory (id INTEGER PRIMARY KEY, project_id TEXT, error TEXT, solution TEXT)")
    db.execute("CREATE TABLE error_file_links (project TEXT, error_id INTEGER, path TEXT)")

    c1, c2, c_merge, c3 = "1" * 40, "2" * 40, "3" * 40, "4" * 40
    db.execute(
        "INSERT INTO git_lineage VALUES (?, ?, ?, ?)",
        ("p", "slot", "app.py", json.dumps({"lineage": [], "complete": False, "stop": "merge or truncated change"})),
    )
    db.execute(
        "INSERT INTO decision_evidence VALUES (?, ?, 0, ?, ?)",
        ("p", 7, c1, json.dumps([["app.py", "f" * 64]])),
    )

    rows = [
        # Newest -> oldest topo order
        {"id": "r3", "kind": "fix", "path": "app.py", "previous": "app.py", "action": "M", "commit": c3, "parents": [c_merge], "date": 300, "added": 5, "removed": 2, "freshness": "historical", "basis": "observed", "review": "pending", "title": "Commit", "subject": "fix: after merge"},
        {"id": "rm", "kind": "merge", "path": "", "commit": c_merge, "parents": [c2, "9" * 40], "date": 250, "freshness": "historical", "basis": "observed", "review": "pending", "title": "Merge"},
        {"id": "r2", "kind": "change", "path": "app.py", "previous": "app.py", "action": "M", "commit": c2, "parents": [c1], "date": 200, "added": 3, "removed": 1, "freshness": "historical", "basis": "observed", "review": "pending", "title": "Commit", "subject": "chore: edit before merge"},
        {"id": "r1", "kind": "feat", "path": "app.py", "previous": "app.py", "action": "A", "commit": c1, "parents": [], "date": 100, "added": 10, "removed": 0, "freshness": "historical", "basis": "observed", "review": "pending", "title": "Commit", "subject": "feat: init"},
        {"id": "m1", "kind": "module", "path": "app.py", "package": ".", "language": "Python", "imports": [], "relative_imports": [], "freshness": "current", "basis": "observed", "review": "pending", "commit": c3},
    ]
    scan_data = {
        "state": "current",
        "head": c3,
        "format": 12,
        "gaps": [],
        "commits": 4,
        "config": {"quick": False, "prefix": "", "exclude": "", "limit": 200},
    }
    decisions = [
        {
            "kind": "decision",
            "basis": "confirmed",
            "decision_id": 7,
            "status": "needs_review",
            "files": ["app.py"],
            "commits": [c1],
            "manual_commits": [],
            "error_ids": [],
            "review_reasons": ["Source file changed: 'app.py'."],
        }
    ]

    extra = summarize_decision_impact(db, "p", "slot", scan_data, rows, decisions)
    imp = next(item for item in extra if item["kind"] == "decision_impact")
    assert imp["decision_id"] == 7
    assert imp["coverage"] == "partial"
    assert any("merge" in g.lower() for g in imp["gaps"])
    assert imp["observed"]["commits"] == 2
    assert imp["observed"]["fixes"] == 1
    assert imp["observed"]["added"] == 8
    assert imp["observed"]["removed"] == 3
    assert imp["observed"]["churn"] == 11

    # Editing a decision marks carried links as pending. They cannot anchor an impact report.
    db.execute("DELETE FROM decision_evidence")
    db.execute("CREATE TABLE decision_commit_links (project, decision_id, revision, commit_id, pending)")
    db.execute("CREATE TABLE decision_error_links (project, decision_id, revision, error_id, pending)")
    db.execute("INSERT INTO decision_commit_links VALUES ('p', 7, 0, ?, 1)", (c1,))
    db.execute("INSERT INTO decision_error_links VALUES ('p', 7, 0, 11, 1)")
    db.execute("INSERT INTO error_memory VALUES (11, 'p', 'Old error', 'Old solution')")
    decisions[0].update(manual_commits=[c1], error_ids=[11])
    extra = summarize_decision_impact(db, "p", "slot", scan_data, rows, decisions)
    imp = next(item for item in extra if item["kind"] == "decision_impact")
    assert imp["coverage"] == "unknown"
    assert imp["observed"]["errors"] == 0
    assert imp["observed"]["commits"] is None
    assert not any(item["kind"] == "error" for item in extra)
    db.close()


def test_multi_decision_priority_workspace_dependents_and_rename_onto_deleted_path(project, tmp_path):
    """Multi-decision impact ranks unknown coverage first, resolves workspace dependents, and ignores rename-onto-deleted reuse."""
    root = project.directory
    (root / "packages" / "core").mkdir(parents=True)
    (root / "packages" / "app").mkdir(parents=True)
    (root / "pyproject.toml").write_text(
        '[tool.uv.workspace]\nmembers = ["packages/*"]\n', encoding="utf-8"
    )
    (root / "packages" / "core" / "pyproject.toml").write_text(
        '[project]\nname = "demo-core"\nversion = "0.1.0"\ndependencies = []\n', encoding="utf-8"
    )
    (root / "packages" / "core" / "core.py").write_text("CORE = 1\n", encoding="utf-8")
    (root / "packages" / "app" / "pyproject.toml").write_text(
        '[project]\nname = "demo-app"\nversion = "0.1.0"\ndependencies = ["demo-core"]\n', encoding="utf-8"
    )
    (root / "old.py").write_text("OLD = 1\n", encoding="utf-8")
    (root / "other.py").write_text("OTHER = 1\n", encoding="utf-8")
    commit(root, "feat: seed workspace and files")
    scan(project)

    with closing(sqlite3.connect(project.database)) as db, db:
        proj_id = find_git_project_id(db, project.scope)
        dec_pkg = add_decision(
            db,
            project_id=proj_id,
            title="Core package contract",
            body="Keep demo-core minimal",
            evidence=capture_evidence(root, [Path("packages/core/core.py")]),
        )
        dec_del = add_decision(
            db,
            project_id=proj_id,
            title="Retire old module",
            body="Old module will be removed",
            evidence=capture_evidence(root, [Path("old.py")]),
        )
        dec_unknown = add_decision(
            db,
            project_id=proj_id,
            title="Unlinked policy",
            body="No git evidence",
            evidence=None,
        )

    # Delete old.py, then rename other.py onto old.py (R100 path reuse!) and fix it.
    (root / "old.py").unlink()
    c_del = commit(root, "chore: delete old.py")
    (root / "other.py").rename(root / "old.py")
    commit(root, "refactor: move other.py onto old.py")
    (root / "old.py").write_text("OTHER = 2\n", encoding="utf-8")
    c_reused_fix = commit(root, "fix: patch relocated other.py at old.py")
    scan(project)

    # Unfiltered multi-decision impact surfaces all 3 decisions; unknown coverage ranks first under budget.
    all_imp = analyze(project, "decisions", include_impact=True)
    pkg_imp = _impact_for(all_imp, dec_pkg)
    assert pkg_imp["coverage"] == "complete"
    assert pkg_imp["inferred"]["dependents"] == 1
    assert any(
        d["via"] == "package_edge" and d["path"] == "packages/app" and d["target"] == "packages/core"
        for d in _by_kind(all_imp, "dependent")
    )

    del_imp = _impact_for(all_imp, dec_del)
    assert del_imp["coverage"] == "complete"
    assert del_imp["observed"]["commits"] == 1
    assert del_imp["observed"]["fixes"] == 0
    assert del_imp["observed"]["deletions"] == 1
    assert del_imp["observed"]["reused_excluded"] == 1
    assert c_reused_fix not in {r["commit"] for r in _by_kind(all_imp, "fix")}
    del_lin = next(
        row for row in _by_kind(all_imp, "decision_lineage") if row["decision_id"] == dec_del
    )
    assert del_lin["deleted_in_commit"] == c_del and del_lin["path_reused"] is True

    tight = analyze(project, "decisions", include_impact=True, budget=1024)
    assert len(json.dumps(tight, ensure_ascii=False, indent=2).encode("utf-8")) <= 1024
    assert tight["items"][0]["kind"] == "decision_impact"
    assert tight["items"][0]["decision_id"] == dec_unknown
    assert tight["items"][0]["coverage"] == "unknown"

    # MCP rejects invalid filters and out-of-range budgets cleanly.
    async def check_mcp_errors():
        params = StdioServerParameters(
            command=sys.executable,
            args=server_args(root, project.database),
            cwd=tmp_path,
            env={"AGENTMEMORY_USAGE": "0"},
        )
        async with Client(params, read_timeout_seconds=20) as client:
            bad_path = await client.call_tool("git_decisions", {"file": "../escape", "include_impact": True})
            bad_commit = await client.call_tool("git_decisions", {"commit": "HEAD~1", "include_impact": True})
            bad_budget = await client.call_tool("git_decisions", {"byte_budget": 512, "include_impact": True})
            return bad_path, bad_commit, bad_budget

    bad_path, bad_commit, bad_budget = asyncio.run(check_mcp_errors())
    assert bad_path.is_error and bad_commit.is_error and bad_budget.is_error


@pytest.mark.parametrize("linked, expected", [("a.py", 1), ("b.py", 0)])
@pytest.mark.parametrize("vacate", ["delete", "rename"])
def test_manual_links_when_renaming_onto_a_vacated_path(project, linked, expected, vacate):
    root = project.directory
    a, b = root / "a.py", root / "b.py"
    a.write_text("FEATURE = 1\n", encoding="utf-8")
    b.write_text("LEGACY = 2\n", encoding="utf-8")
    commit(root, "feat: add two unrelated modules")
    scan(project)
    with closing(sqlite3.connect(project.database)) as db, db:
        pid = find_git_project_id(db, project.scope)
        decision = add_decision(
            db,
            project_id=pid,
            title="Track feature A",
            body="Only a.py is evidence",
            evidence=capture_evidence(root, [Path("a.py")]),
        )
        error = save_error(db, pid, "Manual link", "Path only")
    change(project, action="add", error_id=error, file=linked)

    if vacate == "delete":
        b.unlink()
    else:
        b.rename(root / "legacy.py")
    commit(root, "refactor: retire the original b.py")
    a.rename(b)
    move = commit(root, "refactor: move a.py to b.py")
    scan(project)
    result = analyze(project, "decisions", decision_id=decision, include_impact=True)
    impact = _impact_for(result, decision)
    assert impact["coverage"] == "complete"
    assert impact["observed"]["errors"] == expected
    assert _by_kind(result, "decision_lineage")[0]["lineage"] == [
        {"previous_path": "a.py", "path": "b.py", "commit": move}
    ]

    # A review linked to a specific commit after the rename still identifies A.
    b.write_text("FEATURE = 3\n", encoding="utf-8")
    fix = commit(root, "fix: update the moved feature")
    scan(project)
    finding = next(
        row for row in report(project)["items"]
        if row.get("path") == "b.py" and row.get("commit") == fix
    )
    reviewed = review(project, finding["id"], "error", "Feature bug", "After the move")
    result = analyze(project, "decisions", decision_id=decision, include_impact=True)
    assert _impact_for(result, decision)["observed"]["errors"] == expected + 1
    assert reviewed["record"] in {row["error_id"] for row in _by_kind(result, "error")}
