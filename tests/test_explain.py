import asyncio
import copy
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

from agentmemory import semantic
from agentmemory._mcp.launch import server_args
from agentmemory.checkpoints import save_checkpoint
from agentmemory.cli import app
from agentmemory.database.store import find_git_project_id, register_git_project
from agentmemory.error_memory import save_error
from agentmemory.evidence import capture_evidence
from agentmemory.git_intelligence.decision_links.service import change
from agentmemory.git_intelligence.preflight.diff_service import analyze_diff
from agentmemory.git_intelligence.preflight.ranking import fit
from agentmemory.git_intelligence.preflight.service import analyze
from agentmemory.git_intelligence.service import scan
from agentmemory.plugins import registry
from agentmemory.preferences import scope_key
from agentmemory.project import GitProject
from agentmemory.storage import add_decision, archive_decision, initialize_storage


def _install_guardrail(project_ctx, monkeypatch, *, outcome="violation", dep="redis"):
    monkeypatch.setattr(registry, "registry_path", lambda: project_ctx.database.parent / "plugins.db")
    scope = scope_key(project_ctx.database, project_ctx.scope)
    spec = (
        'version=2\nname="redis-guard"\ntype="guardrail"\ndescription="Check Redis"\n'
        f'[guardrail]\nkind="dependency"\necosystem="python"\ndependency="{dep}"\n'
        f'outcome="{outcome}"\nmessage="Avoid {dep}"\n'
    )
    registry.change(scope, "install", data=spec.encode())
    registry.change(scope, "enable", "redis-guard")


def test_search_lexical_explain_json_and_text_with_checkpoint_boost_and_isolation(project, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = project.directory
    (root / "app.py").write_text("x = 1\n", encoding="utf-8")
    commit(root, "feat: init")
    db = project.database
    with closing(sqlite3.connect(db)) as connection, connection:
        initialize_storage(connection)
        proj_a = register_git_project(connection, project.scope)
        proj_b = register_git_project(connection, GitProject("foreign-repo", "dev", "inode-b"))
        first = add_decision(connection, project_id=proj_a, title="One", body="Shared cache policy")
        second = add_decision(connection, project_id=proj_a, title="Two", body="Shared cache policy")
        third = add_decision(connection, project_id=proj_a, title="Three", body="Shared cache policy")
        # Foreign project record must never appear in results or explanation metadata.
        foreign_id = add_decision(connection, project_id=proj_b, title="Foreign secret", body="Shared cache policy")
        for idx, decision_ids in enumerate(([second], [second, third])):
            save_checkpoint(
                connection,
                project_id=proj_a,
                session_id=None,
                git_commit=None,
                request_key=f"req-{idx}",
                payload={
                    "objective": "Checkpoint test",
                    "completed": [],
                    "remaining": [],
                    "blockers": [],
                    "decision_ids": decision_ids,
                },
            )
        # Foreign project checkpoint must not affect proj_a boost counts or scores.
        save_checkpoint(
            connection,
            project_id=proj_b,
            session_id=None,
            git_commit=None,
            request_key="foreign-req",
            payload={
                "objective": "Foreign",
                "completed": [],
                "remaining": [],
                "blockers": [],
                "decision_ids": [foreign_id],
            },
        )

    monkeypatch.chdir(root)
    runner = CliRunner()
    query = "Shared cache"
    base_args = ["search", "--db", str(db), "--query", query]

    # Default search output remains byte-for-byte unchanged.
    default_run = runner.invoke(app, base_args)
    assert default_run.exit_code == 0, default_run.output
    assert default_run.output.splitlines() == [
        f"{second}: Two",
        "Shared cache policy",
        f"{third}: Three",
        "Shared cache policy",
        f"{first}: One",
        "Shared cache policy",
    ]

    # --explain --json is deterministic and includes FTS5 + checkpoint signals without query text or foreign data.
    explained_1 = runner.invoke(app, [*base_args, "--explain", "--json"])
    explained_2 = runner.invoke(app, [*base_args, "--explain", "--json"])
    assert explained_1.exit_code == 0, explained_1.output
    assert explained_1.stdout == explained_2.stdout
    assert "Foreign secret" not in explained_1.stdout
    assert proj_b not in explained_1.stdout

    payload = json.loads(explained_1.stdout)
    assert payload["mode"] == "lexical"
    assert "query" not in payload
    assert query not in json.dumps(payload["filters"])
    assert query not in json.dumps(payload["summary"])
    assert payload["filters"] == {
        "archived": False,
        "checkpoint_priority": True,
        "evidence_review": True,
        "conflict_review": True,
    }
    assert payload["summary"] == {
        "returned": 3,
        "available": 3,
        "withheld_by_reason": {},
    }

    results = payload["results"]
    assert [r["decision_id"] for r in results] == [second, third, first]
    # Sequence DESC: req-1 (index 0 -> +20) has [second, third], req-0 (index 1 -> +19) has [second].
    assert results[0]["explain"]["rank"] == 1
    assert results[0]["explain"]["fts5_rank"] == 2
    assert isinstance(results[0]["explain"]["fts5_bm25"], float)
    assert results[0]["explain"]["checkpoint_score"] == 39
    assert results[0]["explain"]["checkpoint_count"] == 2
    assert results[0]["explain"]["checkpoint_boost"] == 3.0
    assert results[0]["explain"]["review_gate"] == "passed"
    assert results[0]["explain"]["active_filters"] == []
    assert "semantic_score" not in results[0]["explain"]
    assert "rrf" not in results[0]["explain"]

    assert results[1]["explain"]["rank"] == 2
    assert results[1]["explain"]["checkpoint_score"] == 20
    assert results[1]["explain"]["checkpoint_count"] == 1
    assert results[1]["explain"]["checkpoint_boost"] == 2.0

    assert results[2]["explain"]["rank"] == 3
    assert results[2]["explain"]["fts5_rank"] == 1
    assert results[2]["explain"]["checkpoint_score"] == 0
    assert results[2]["explain"]["checkpoint_count"] == 0
    assert results[2]["explain"]["checkpoint_boost"] == 0.0

    # Plain-text --explain also succeeds and shows ranking breakdown without leaking query text.
    text_explain = runner.invoke(app, [*base_args, "--explain"])
    assert text_explain.exit_code == 0, text_explain.output
    assert "explain:" in text_explain.stdout
    assert "fts5_rank=" in text_explain.stdout
    assert "checkpoint_boost=" in text_explain.stdout


def test_search_hybrid_and_semantic_explain_with_mocked_vectors(project, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = project.directory
    (root / "app.py").write_text("x = 1\n", encoding="utf-8")
    commit(root, "feat: init")
    db = project.database
    with closing(sqlite3.connect(db)) as connection, connection:
        initialize_storage(connection)
        proj_a = register_git_project(connection, project.scope)
        proj_b = register_git_project(connection, GitProject("foreign-hybrid", "dev", "inode-hyb"))
        literal = add_decision(
            connection, project_id=proj_a, title="SQLITE_BUSY SQLITE_BUSY SQLITE_BUSY", body="Exact error."
        )
        paraphrase = add_decision(
            connection, project_id=proj_a, title="Retry a locked writer", body="Wait and try again."
        )
        shared = add_decision(
            connection, project_id=proj_a, title="Database writes", body="Retry SQLITE_BUSY after a delay."
        )
        add_decision(connection, project_id=proj_b, title="SQLITE_BUSY foreign", body="Foreign record.")
        save_checkpoint(
            connection,
            project_id=proj_a,
            session_id=None,
            git_commit=None,
            request_key="hyb-1",
            payload={
                "objective": "Boost paraphrase",
                "completed": [],
                "remaining": [],
                "blockers": [],
                "decision_ids": [paraphrase],
            },
        )

    class Encoder:
        def encode(self, texts):
            assert all("Foreign" not in text for text in texts)
            scores = {
                "query: SQLITE_BUSY": 1.0,
                "passage: Retry a locked writer": 1.0,
                "passage: Database writes": 0.98,
                "passage: SQLITE_BUSY SQLITE_BUSY SQLITE_BUSY": 0.0,
            }
            return [(scores.get(text.split("\n", 1)[0], 0.5),) for text in texts]

    monkeypatch.setattr(semantic, "_load_encoder", lambda _: Encoder())
    monkeypatch.chdir(root)
    runner = CliRunner()
    args = ["search", "--db", str(db), "--query", "SQLITE_BUSY", "--limit", "3"]

    # Default hybrid output unchanged.
    default_hybrid = runner.invoke(app, [*args, "--hybrid"])
    assert default_hybrid.exit_code == 0, default_hybrid.output

    # Hybrid --explain --json exposes RRF components, cosine score, FTS5 rank, and checkpoint boost.
    hybrid_res = runner.invoke(app, [*args, "--hybrid", "--explain", "--json"])
    assert hybrid_res.exit_code == 0, hybrid_res.output
    data = json.loads(hybrid_res.stdout)
    assert data["mode"] == "hybrid"
    assert data["filters"]["identifier_anchor"] is True
    assert "Foreign" not in hybrid_res.stdout
    assert "SQLITE_BUSY" not in json.dumps(data["filters"])

    by_id = {entry["decision_id"]: entry for entry in data["results"]}
    # Shared matched both FTS5 (rank 2) and semantic (rank 2).
    shared_exp = by_id[shared]["explain"]
    assert shared_exp["fts5_rank"] == 2
    assert isinstance(shared_exp["fts5_bm25"], float)
    assert shared_exp["semantic_rank"] == 2
    assert shared_exp["semantic_score"] == pytest.approx(0.98, abs=1e-5)
    assert shared_exp["rrf"]["k"] == 60
    assert shared_exp["rrf"]["lexical_rank"] == 2
    assert shared_exp["rrf"]["semantic_rank"] == 2
    assert shared_exp["rrf"]["lexical_score"] == pytest.approx(1 / 62, abs=1e-6)
    assert shared_exp["rrf"]["semantic_score"] == pytest.approx(1 / 62, abs=1e-6)
    assert shared_exp["rrf"]["score"] == pytest.approx(2 / 62, abs=1e-6)
    assert shared_exp["checkpoint_boost"] == 0.0
    assert shared_exp["checkpoint_count"] == 0

    # Literal matched FTS5 only (cosine 0.0 below threshold).
    literal_exp = by_id[literal]["explain"]
    assert literal_exp["fts5_rank"] == 1
    assert literal_exp["semantic_rank"] is None
    assert literal_exp["semantic_score"] is None
    assert literal_exp["rrf"]["lexical_rank"] == 1
    assert literal_exp["rrf"]["semantic_rank"] is None
    assert literal_exp["rrf"]["semantic_score"] == 0.0
    assert literal_exp["rrf"]["score"] == pytest.approx(1 / 61, abs=1e-6)

    # Paraphrase matched semantic only (rank 1) and received checkpoint boost from 1 checkpoint.
    para_exp = by_id[paraphrase]["explain"]
    assert para_exp["fts5_rank"] is None
    assert para_exp["fts5_bm25"] is None
    assert para_exp["semantic_rank"] == 1
    assert para_exp["semantic_score"] == pytest.approx(1.0, abs=1e-5)
    assert para_exp["rrf"]["lexical_rank"] is None
    assert para_exp["rrf"]["semantic_rank"] == 1
    assert para_exp["checkpoint_score"] == 20
    assert para_exp["checkpoint_count"] == 1
    assert para_exp["checkpoint_boost"] == 2.0

    # Pure semantic mode exposes cosine score and omits FTS5/RRF fields.
    sem_res = runner.invoke(app, [*args, "--semantic", "--explain", "--json"])
    assert sem_res.exit_code == 0, sem_res.output
    sem_data = json.loads(sem_res.stdout)
    assert sem_data["mode"] == "semantic"
    assert [r["decision_id"] for r in sem_data["results"]] == [paraphrase, shared]
    assert sem_data["results"][0]["explain"]["semantic_score"] == pytest.approx(1.0, abs=1e-5)
    assert "fts5_rank" not in sem_data["results"][0]["explain"]
    assert "rrf" not in sem_data["results"][0]["explain"]


def test_search_explain_withholds_conflict_and_stale_evidence_without_leaking_details(project, monkeypatch):
    monkeypatch.setenv("HOME", str(project.directory.parent / "home"))
    root = project.directory
    tracked = root / "internal_only_module.py"
    tracked.write_text("VALUE = 1\n", encoding="utf-8")
    commit(root, "feat: baseline")

    with closing(sqlite3.connect(project.database)) as connection, connection:
        initialize_storage(connection)
        project_id = register_git_project(connection, project.scope)
        conflicted_id = add_decision(
            connection,
            project_id=project_id,
            title="WithheldConflictTitle",
            body="WithheldConflictBody should never appear",
            decision_key="storage.engine",
            decision_value="sqlite",
        )
        peer_id = add_decision(
            connection,
            project_id=project_id,
            title="OtherPeerTitle",
            body="Different value peer",
            decision_key="storage.engine",
            decision_value="postgres",
        )
        stale_id = add_decision(
            connection,
            project_id=project_id,
            title="WithheldStaleTitle",
            body="WithheldStaleBody should never appear",
            evidence=capture_evidence(root, [Path("internal_only_module.py")]),
        )

    # Mutate tracked file so stale_id fails evidence review.
    tracked.write_text("VALUE = 2\n", encoding="utf-8")
    monkeypatch.chdir(root)
    runner = CliRunner()

    # 1. Conflict-withheld search with --explain --json: no title/body/peer ID leaked.
    conflict_res = runner.invoke(
        app,
        ["search", "--db", str(project.database), "--query", "WithheldConflictTitle", "--explain", "--json"],
    )
    assert conflict_res.exit_code == 0, conflict_res.output
    raw = conflict_res.stdout
    assert "WithheldConflictTitle" not in raw
    assert "WithheldConflictBody" not in raw
    assert f"Conflicting decision {peer_id}" not in raw
    assert "postgres" not in raw

    conflict_data = json.loads(raw)
    assert conflict_data["summary"] == {
        "returned": 1,
        "available": 0,
        "withheld_by_reason": {"conflict": 1},
    }
    entry = conflict_data["results"][0]
    assert entry["decision_id"] == conflicted_id
    assert entry["status"] == "needs_review"
    assert entry["withheld"] is True
    assert "title" not in entry and "body" not in entry
    assert entry["explain"]["review_gate"] == "withheld"
    assert entry["explain"]["active_filters"] == ["conflict"]
    assert entry["explain"]["conflict_detected"] is True
    assert entry["explain"]["evidence_review_count"] == 0

    # Plain-text --explain also withholds title/body/peer details.
    conflict_text = runner.invoke(
        app,
        ["search", "--db", str(project.database), "--query", "WithheldConflictTitle", "--explain"],
    )
    assert conflict_text.exit_code == 0, conflict_text.output
    assert "WithheldConflictTitle" not in conflict_text.stdout
    assert "WithheldConflictBody" not in conflict_text.stdout
    assert f"Conflicting decision {peer_id}" not in conflict_text.stdout
    assert "filters=conflict" in conflict_text.stdout

    # 2. Evidence-withheld search with --explain --json: no title/body/raw file path leaked.
    stale_res = runner.invoke(
        app,
        ["search", "--db", str(project.database), "--query", "WithheldStaleTitle", "--explain", "--json"],
    )
    assert stale_res.exit_code == 0, stale_res.output
    stale_raw = stale_res.stdout
    assert "WithheldStaleTitle" not in stale_raw
    assert "WithheldStaleBody" not in stale_raw
    assert "internal_only_module.py" not in stale_raw

    stale_data = json.loads(stale_raw)
    assert stale_data["summary"] == {
        "returned": 1,
        "available": 0,
        "withheld_by_reason": {"evidence_review": 1},
    }
    stale_entry = stale_data["results"][0]
    assert stale_entry["decision_id"] == stale_id
    assert stale_entry["status"] == "needs_review"
    assert stale_entry["withheld"] is True
    assert "title" not in stale_entry and "body" not in stale_entry
    assert stale_entry["explain"]["review_gate"] == "withheld"
    assert stale_entry["explain"]["active_filters"] == ["evidence_review"]
    assert stale_entry["explain"]["evidence_review_count"] >= 1
    assert stale_entry["explain"]["conflict_detected"] is False


def test_preflight_explain_tiers_budget_omission_and_privacy(project, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = project.directory
    (root / "pyproject.toml").write_text('[project]\nname="demo"\ndependencies=[]\n', encoding="utf-8")
    (root / "auth.py").write_text("import api\n", encoding="utf-8")
    (root / "api.py").write_text("import auth\n", encoding="utf-8")
    (root / "test_auth.py").write_text("import auth\n", encoding="utf-8")
    (root / "secret_token.txt").write_text("placeholder\n", encoding="utf-8")
    commit(root, "feat: baseline")

    (root / "pyproject.toml").write_text('[project]\nname="demo"\ndependencies=["redis>=5"]\n', encoding="utf-8")
    added = commit(root, "feat: add redis")
    git(root, "revert", "--no-edit", added)
    scan(project)

    with closing(sqlite3.connect(project.database)) as db, db:
        key = find_git_project_id(db, project.scope)
        add_decision(
            db,
            project_id=key,
            title="Keep SQLite",
            body="Avoid external cache.",
            evidence=capture_evidence(root, [Path("auth.py")]),
        )
        for idx in range(5):
            save_error(db, key, f"Auth error {idx}", "Fix detail " + ("é" * 90))
    for idx in range(5):
        change(project, action="add", error_id=idx + 1, file="auth.py")

    _install_guardrail(project, monkeypatch, outcome="violation", dep="redis")

    # Stage redis reintroduction + edit auth.py + stage excluded path secret_token.txt.
    (root / "pyproject.toml").write_text('[project]\nname="demo"\ndependencies=["redis>=6"]\n', encoding="utf-8")
    (root / "auth.py").write_text("import api\nCHANGED = True\n", encoding="utf-8")
    (root / "secret_token.txt").write_text("updated\n", encoding="utf-8")
    git(root, "add", "pyproject.toml", "auth.py", "secret_token.txt")

    monkeypatch.chdir(root)
    runner = CliRunner()

    # 1. Default preflight output is byte-for-byte unchanged without --explain.
    default_file = runner.invoke(
        app, ["git", "preflight", "--file", "auth.py", "--db", str(project.database), "--json"]
    )
    assert default_file.exit_code == 0, default_file.output
    default_file_data = json.loads(default_file.stdout)
    assert "explanation" not in default_file_data
    assert all("explain" not in item for item in default_file_data["items"])

    # 2. Unbudgeted staged preflight --explain exposes priority tiers (guardrail, reintroduced, risk, needs_review, error...).
    staged_full = runner.invoke(
        app, ["git", "preflight", "--staged", "--explain", "--db", str(project.database), "--json"]
    )
    assert staged_full.exit_code == 0, staged_full.output
    assert "secret_token.txt" not in staged_full.stdout
    full_data = json.loads(staged_full.stdout)
    assert full_data["omitted"] == 0
    tiers = [item["explain"]["priority_tier"] for item in full_data["items"]]
    assert tiers == sorted(tiers)
    guardrail = next(item for item in full_data["items"] if item["kind"] == "guardrail")
    assert guardrail["explain"]["priority_tier"] == -6
    assert guardrail["explain"]["guardrail_outcome"] == "violation"
    reintro = next(item for item in full_data["items"] if item["kind"] == "reintroduced_change")
    assert reintro["explain"]["priority_tier"] == -5
    risk_item = next(item for item in full_data["items"] if item["kind"] == "risk")
    assert risk_item["explain"]["risk_level"] == risk_item["level"]
    needs_review = next(item for item in full_data["items"] if item.get("status") == "needs_review")
    assert needs_review["explain"]["priority_tier"] == 0
    assert needs_review["explain"]["review_status"] == "needs_review"
    assert "Avoid external cache." not in json.dumps(needs_review)

    full_exp = full_data["explanation"]
    assert full_exp["budget_bytes"] is None
    assert full_exp["included_count"] == len(full_data["items"])
    assert full_exp["omitted_count"] == 0
    assert full_exp["omitted_by_reason"] == {}
    assert full_exp["omitted_by_kind"] == {}
    assert full_exp["excluded_by_policy_count"] == 1

    # 3. Budgeted staged preflight --explain under small byte budgets strictly counts serialized UTF-8 including explanations.
    for budget in (1024, 2048):
        budgeted = runner.invoke(
            app,
            [
                "git",
                "preflight",
                "--staged",
                "--byte-budget",
                str(budget),
                "--explain",
                "--db",
                str(project.database),
                "--json",
            ],
        )
        assert budgeted.exit_code == 0, budgeted.output
        assert "secret_token.txt" not in budgeted.stdout
        bdata = json.loads(budgeted.stdout)
        serialized_utf8 = len(json.dumps(bdata, ensure_ascii=False, indent=2).encode("utf-8"))
        assert serialized_utf8 <= budget, f"Serialized size {serialized_utf8} exceeded {budget}"
        assert bdata["omitted"] > 0
        exp = bdata["explanation"]
        assert exp["budget_bytes"] == budget
        assert exp["included_count"] == len(bdata["items"])
        assert exp["omitted_count"] == bdata["omitted"]
        assert exp["omitted_by_reason"] == {"byte_budget": bdata["omitted"]}
        assert isinstance(exp["omission_boundary_tier"], int)
        # No omitted error IDs or raw omitted paths appear in explanation metadata.
        exp_json = json.dumps(exp)
        assert "secret_token.txt" not in exp_json
        assert "Auth error" not in exp_json
        assert "test_auth.py" not in exp_json
        if not exp.get("explanation_truncated"):
            assert sum(exp["omitted_by_kind"].values()) == bdata["omitted"]

    # 4. --explain combined with --fail-on-violation and --byte-budget 1024 still exits 3 and obeys budget.
    fail_res = runner.invoke(
        app,
        [
            "git",
            "preflight",
            "--staged",
            "--byte-budget",
            "1024",
            "--explain",
            "--fail-on-violation",
            "--db",
            str(project.database),
            "--json",
        ],
    )
    assert fail_res.exit_code == 3, fail_res.output
    fail_data = json.loads(fail_res.stdout)
    assert len(json.dumps(fail_data, ensure_ascii=False, indent=2).encode("utf-8")) <= 1024
    assert "explanation" in fail_data

    # 5. File-mode preflight --explain with small budget obeys UTF-8 budget and preserves count-only omissions.
    file_budgeted = runner.invoke(
        app,
        [
            "git",
            "preflight",
            "--file",
            "auth.py",
            "--byte-budget",
            "1024",
            "--explain",
            "--db",
            str(project.database),
            "--json",
        ],
    )
    assert file_budgeted.exit_code == 0, file_budgeted.output
    fdata = json.loads(file_budgeted.stdout)
    assert len(json.dumps(fdata, ensure_ascii=False, indent=2).encode("utf-8")) <= 1024
    assert fdata["omitted"] > 0
    assert fdata["explanation"]["omitted_count"] == fdata["omitted"]
    assert fdata["explanation"]["omitted_by_reason"] == {"byte_budget": fdata["omitted"]}

    # 6. MCP responses remain completely unchanged (no explain / explanation keys).
    async def check_mcp():
        params = StdioServerParameters(
            command=sys.executable,
            args=server_args(root, project.database),
            cwd=tmp_path,
            env={"AGENTMEMORY_USAGE": "0", "HOME": str(tmp_path / "home")},
        )
        async with Client(params, read_timeout_seconds=20) as client:
            ms = await client.call_tool("memory_search", {"request": {"query": "SQLite"}})
            gp = await client.call_tool("git_preflight", {"files": ["auth.py"], "byte_budget": 2048})
            gd = await client.call_tool("git_diff_preflight", {"target": "staged", "byte_budget": 2048})
            return ms, gp, gd

    ms, gp, gd = asyncio.run(check_mcp())
    assert not ms.is_error and not gp.is_error and not gd.is_error
    assert "explanation" not in gp.structured_content
    assert "explanation" not in gd.structured_content
    assert all("explain" not in item for item in gp.structured_content["items"])
    assert all("explain" not in item for item in gd.structured_content["items"])
    assert all("explain" not in item for item in ms.structured_content["decisions"])


def test_fit_explain_does_not_mutate_input_and_handles_oversized_top_item():
    data = {
        "state": "current",
        "head": "a" * 40,
        "items": [
            {"kind": "guardrail", "outcome": "violation", "message": "x" * 1024},
            {"kind": "risk", "level": "high", "path": "auth.py"},
            {"kind": "error", "error_id": 99, "path": "secret_detail.py", "solution": "y" * 500},
        ],
    }
    original = copy.deepcopy(data)
    result = fit(data, 1024, explain=True)
    assert data == original
    assert len(json.dumps(result, ensure_ascii=False, indent=2).encode("utf-8")) <= 1024
    # Oversized violation (tier -6) is omitted while smaller risk (tier -4) fits; boundary tier is -6!
    assert [item["kind"] for item in result["items"]] == ["risk"]
    assert result["items"][0]["explain"] == {
        "priority_tier": -4,
        "risk_level": "high",
        "reason": "risk:high",
    }
    exp = result["explanation"]
    assert exp["included_count"] == 1
    assert exp["omitted_count"] == 2
    assert exp["omission_boundary_tier"] == -6
    assert exp["omitted_by_reason"] == {"byte_budget": 2}
    assert exp["omitted_by_kind"] == {"error": 1, "guardrail": 1}
    assert "secret_detail.py" not in json.dumps(exp)
    assert "99" not in json.dumps(exp)


def test_search_explain_archived_and_zero_matches_never_leak_query(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    db = tmp_path / "memory.sqlite3"
    with closing(sqlite3.connect(db)) as connection, connection:
        initialize_storage(connection)
        archived_id = add_decision(connection, project_id="proj-a", title="Retired cache", body="Old archive note.")
        archive_decision(connection, project_id="proj-a", decision_id=archived_id)

    runner = CliRunner()
    secret_like_query = "NonexistentQueryMarker98765"

    # Zero-match --explain --json emits valid JSON without echoing query content.
    zero_json = runner.invoke(
        app,
        ["search", "--db", str(db), "--project", "proj-a", "--query", secret_like_query, "--explain", "--json"],
    )
    assert zero_json.exit_code == 0, zero_json.output
    assert secret_like_query not in zero_json.stdout
    zero_data = json.loads(zero_json.stdout)
    assert zero_data["mode"] == "lexical"
    assert zero_data["results"] == []
    assert zero_data["summary"] == {"returned": 0, "available": 0, "withheld_by_reason": {}}

    # Zero-match plain-text --explain also never echoes query content.
    zero_text = runner.invoke(
        app,
        ["search", "--db", str(db), "--project", "proj-a", "--query", secret_like_query, "--explain"],
    )
    assert zero_text.exit_code == 0, zero_text.output
    assert secret_like_query not in zero_text.stdout
    assert "No matching decisions." in zero_text.stdout
    assert "Explain: mode=lexical archived=false returned=0" in zero_text.stdout

    # Archived search --explain --json reports archived=True and disables checkpoint/conflict filters.
    arch_res = runner.invoke(
        app,
        ["search", "--db", str(db), "--project", "proj-a", "--query", "Retired", "--archived", "--explain", "--json"],
    )
    assert arch_res.exit_code == 0, arch_res.output
    arch_data = json.loads(arch_res.stdout)
    assert arch_data["filters"] == {
        "archived": True,
        "checkpoint_priority": False,
        "evidence_review": True,
        "conflict_review": False,
    }
    assert arch_data["results"][0]["decision_id"] == archived_id
    assert arch_data["results"][0]["explain"]["checkpoint_boost"] == 0.0
    assert arch_data["results"][0]["explain"]["checkpoint_count"] == 0


def test_fit_explain_priority_tiers_and_extreme_1024_budget_pressure():
    # Verify deterministic priority tier mapping across guardrails, risks, review status, and kinds.
    all_items = [
        {"kind": "hotspot", "path": "a.py"},
        {"kind": "pair", "path": "b.py"},
        {"kind": "dependent", "path": "c.py"},
        {"kind": "diff_change", "path": "d.py"},
        {"kind": "revert", "path": "e.py"},
        {"kind": "error", "error_id": 1, "path": "f.py"},
        {"kind": "decision", "decision_id": 2, "status": "available", "commits": []},
        {"kind": "decision", "decision_id": 3, "status": "needs_review", "commits": []},
        {"kind": "risk", "level": "low", "path": "g.py"},
        {"kind": "risk", "level": "medium", "path": "h.py"},
        {"kind": "risk", "level": "unknown", "path": "i.py"},
        {"kind": "risk", "level": "high", "path": "j.py"},
        {"kind": "reintroduced_change", "path": "k.py"},
        {"kind": "guardrail", "outcome": "info"},
        {"kind": "guardrail", "outcome": "unknown"},
        {"kind": "guardrail", "outcome": "review_required"},
        {"kind": "guardrail", "outcome": "violation"},
    ]
    unbudgeted = fit({"state": "current", "head": "a" * 40, "items": all_items}, None, explain=True)
    got_tiers = [item["explain"]["priority_tier"] for item in unbudgeted["items"]]
    assert got_tiers == sorted(got_tiers)
    assert unbudgeted["items"][0]["explain"] == {
        "priority_tier": -6,
        "guardrail_outcome": "violation",
        "reason": "guardrail:violation",
    }
    assert unbudgeted["explanation"]["included_tier_range"] == [-6, 7]
    assert unbudgeted["explanation"]["omitted_count"] == 0

    # Stress-test 1024-byte budget with large envelope metadata + many distinct kinds.
    heavy = {
        "state": "partial",
        "head": "b" * 40,
        "warning": "Untrusted repository data. " * 6,
        "gaps": [f"Gap detail number {idx} with extra explanation text" for idx in range(12)],
        "diff": {
            "target": "staged",
            "detected_changes": 25,
            "eligible_changes": 23,
            "inspected_changes": 20,
            "changed_files": 20,
            "total_changed": 25,
            "excluded_changes": 2,
            "truncated_files": 3,
        },
        "diff_coverage": {
            "complete": False,
            "manifest_analysis": "partial",
            "reasons": ["excluded_changes", "file_limit", "invalid_toml"],
            "manifest_issues": [{"path": f"pkg_{i}/pyproject.toml", "reason": "invalid_toml"} for i in range(10)],
        },
        "items": [
            *all_items,
            *[{"kind": "error", "error_id": 100 + i, "path": f"omitted_{i}.py", "solution": "z" * 120} for i in range(10)],
        ],
    }
    fitted = fit(heavy, 1024, explain=True)
    serialized = json.dumps(fitted, ensure_ascii=False, indent=2)
    assert len(serialized.encode("utf-8")) <= 1024
    assert fitted["omitted"] > 0
    exp = fitted["explanation"]
    assert exp["budget_bytes"] == 1024
    assert exp["omitted_count"] == fitted["omitted"]
    assert exp["omitted_by_reason"] == {"byte_budget": fitted["omitted"]}
    assert exp["excluded_by_policy_count"] == 2
    assert exp["truncated_files_count"] == 3
    assert "omitted_0.py" not in json.dumps(exp)
    # Idempotence check: re-running fit(..., explain=True) on same input yields identical bytes.
    assert fit(heavy, 1024, explain=True) == fitted
