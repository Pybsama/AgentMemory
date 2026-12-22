import asyncio
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest
from mcp import Client, StdioServerParameters
from typer.testing import CliRunner

from agentmemory.cli import app
from agentmemory.embedding_model import model_directory


def test_mcp_stdio_decisions_across_worktrees(tmp_path, capfd, monkeypatch):
    if shutil.which("git") is None:
        pytest.skip("Git is required for the MCP worktree integration test.")

    def git(cwd, *args):
        subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)

    primary = tmp_path / "main checkout"
    linked = tmp_path / "linked checkout"
    independent = tmp_path / "independent clone"
    db = tmp_path / "shared memory.sqlite3"
    synthetic_secret = "ghp_" + "SampleCredential" * 3
    primary.mkdir()
    git(primary, "init", "--quiet")
    source = primary / "storage.txt"
    source.write_text("original evidence", encoding="utf-8")
    (primary / ".env.local").write_text("PUBLIC_OPTION=demo", encoding="utf-8")
    git(primary, "add", "--", source.name)
    git(
        primary, "-c", "user.name=AgentMemory Test", "-c", "user.email=mcp@example.invalid",
        "-c", "commit.gpgsign=false", "-c", "core.hooksPath=missing-hooks",
        "commit", "--quiet", "-m", "Record source",
    )
    git(primary, "worktree", "add", "--quiet", "--detach", str(linked))
    git(tmp_path, "clone", "--quiet", str(primary), str(independent))

    server_env = None
    if os.environ.get("AGENTMEMORY_TEST_SEMANTIC") == "1":
        # The SDK forwards only selected inherited variables to stdio subprocesses.
        server_env = {"AGENTMEMORY_MODEL_DIR": str(model_directory())}

    def client(worktree, *, mode="auto"):
        return Client(
            StdioServerParameters(
                command=sys.executable,
                args=["-I", "-m", "agentmemory.mcp_server", "--worktree", str(worktree), "--db", str(db)],
                cwd=tmp_path,
                env=server_env,
            ),
            mode=mode,
            read_timeout_seconds=15,
        )

    async def exercise():
        async with client(primary) as producer:
            assert producer.protocol_version == "2026-07-28"
            listing = await producer.list_tools()
            tools = {tool.name: tool for tool in listing.tools}
            assert set(tools) == {
                "memory_store", "memory_get", "memory_search", "session_checkpoint", "session_resume", "error_store", "error_search", "git_overview", "git_findings", "git_explain", "git_preflight", "git_diff_preflight", "git_onboarding", "git_architecture", "git_architecture_diff", "git_dependency_history", "git_decisions"
            }
            assert tools["memory_get"].annotations.read_only_hint is True
            assert tools["memory_search"].annotations.read_only_hint is False
            assert tools["memory_search"].annotations.destructive_hint is False
            assert tools["memory_store"].annotations.read_only_hint is False
            assert tools["session_checkpoint"].annotations.idempotent_hint is True
            assert tools["session_resume"].annotations.read_only_hint is True

            empty = await producer.call_tool("memory_search", {"request": {"query": "SQLite"}})
            missing = await producer.call_tool("memory_get", {"request": {"decision_id": 1}})
            assert empty.structured_content == {"decisions": []}
            assert missing.is_error and missing.content[0].text.endswith("Decision not found.")
            missing_message = missing.content[0].text
            assert not db.exists()

            invalid = await producer.call_tool(
                "memory_store",
                {"request": {"title": "SQLite", "body": "Local decision", "project_id": "other"}},
            )
            assert invalid.is_error
            assert not db.exists()

            saved = await producer.call_tool(
                "memory_store",
                {"request": {
                    "title": "Use SQLite",
                    "body": "Store decisions locally.",
                    "decision_key": "database.engine",
                    "decision_value": "sqlite",
                    "evidence_paths": [source.name],
                }},
            )
            assert not saved.is_error
            decision_id = saved.structured_content["decision_id"]
            error_request = {"error": "Database busy", "solution": "Close the second writer"}
            recorded = await producer.call_tool("error_store", {"request": error_request})
            assert recorded.structured_content["error_id"] == 1
            search_request = {"request": {"query": "busy"}}
            recalled = await producer.call_tool("error_search", search_request)
            assert recalled.structured_content["errors"][0]["solution"] == error_request["solution"]
            related = await producer.call_tool("error_search", {"request": {
                "query": "Database busy, line 101", "similar": True,
            }})
            assert related.structured_content["errors"][0]["score"] == 100

            forbidden_store = await producer.call_tool("memory_store", {"request": {
                "title": "Synthetic credential sample",
                "body": synthetic_secret,
            }})
            assert forbidden_store.is_error
            assert "Potential secret detected." in forbidden_store.content[0].text
            assert synthetic_secret not in forbidden_store.content[0].text
            invalid_secret = await producer.call_tool("memory_store", {"request": {
                "title": synthetic_secret + "x" * 300,
                "body": "The credential appears in an oversized title.",
            }})
            assert invalid_secret.is_error
            assert "Invalid tool arguments." in invalid_secret.content[0].text
            assert synthetic_secret[:20] not in invalid_secret.content[0].text
            forbidden_file = await producer.call_tool("memory_store", {"request": {
                "title": "Attempt to reference a credential file",
                "body": "Synthetic evidence check",
                "evidence_paths": [".env.local"],
            }})
            assert forbidden_file.is_error
            assert "Credential files cannot be used as evidence." in forbidden_file.content[0].text
            assert ".env.local" not in forbidden_file.content[0].text

            async def save_checkpoint(**request):
                return await producer.call_tool("session_checkpoint", {"request": request})

            async def resume(client, **request):
                return await client.call_tool("session_resume", {"request": request})

            checkpoint = {
                "request_key": "test-first-checkpoint",
                "objective": "Continue the storage refactor",
                "completed": ["Chose local storage"],
                "remaining": ["Add the migration test"],
                "blockers": ["Fixture still needed"],
                "decision_ids": [decision_id],
            }
            invalid = await save_checkpoint(**{**checkpoint, "decision_ids": [999]})
            assert invalid.is_error
            rejected_checkpoint = await save_checkpoint(**{**checkpoint, "blockers": [synthetic_secret]})
            assert rejected_checkpoint.is_error
            assert "Potential secret detected." in rejected_checkpoint.content[0].text
            assert synthetic_secret not in rejected_checkpoint.content[0].text
            saved_checkpoint = await save_checkpoint(**checkpoint)
            assert not saved_checkpoint.is_error
            receipt = saved_checkpoint.structured_content
            session_id = receipt["session_id"]
            checkpoint_id = receipt["checkpoint_id"]
            retried = await save_checkpoint(**checkpoint)
            assert retried.structured_content == receipt
            conflict = await save_checkpoint(**{**checkpoint, "objective": "Different objective"})
            assert conflict.is_error and "already used" in conflict.content[0].text

            latest = await save_checkpoint(**{
                **checkpoint, "request_key": "test-second-checkpoint", "session_id": session_id,
                "remaining": ["Run the migration test"],
            })
            assert latest.structured_content["checkpoint_id"] != checkpoint_id

            async with client(linked, mode="legacy") as consumer:
                assert consumer.protocol_version.startswith("2025-")
                repeated = await consumer.call_tool("memory_store", {"request": {
                    "title": "Use SQLite", "body": "Store decisions locally.",
                    "decision_key": "database.engine", "decision_value": "sqlite", "evidence_paths": [source.name],
                }})
                assert not repeated.is_error, repeated.content
                assert repeated.structured_content == {"decision_id": decision_id}
                found = await consumer.call_tool(
                    "memory_get", {"request": {"decision_id": decision_id}}
                )
                assert not found.is_error
                assert found.structured_content["body"] == "Store decisions locally."
                assert found.structured_content["status"] == "available"
                assert found.structured_content["untrusted_data"] is True
                matches = await consumer.call_tool(
                    "memory_search", {"request": {"query": "SQLite locally", "limit": 1}}
                )
                assert matches.structured_content["decisions"][0]["decision_id"] == decision_id
                if os.environ.get("AGENTMEMORY_TEST_SEMANTIC") == "1":
                    for mode in ("semantic", "hybrid"):
                        similar = await consumer.call_tool("memory_search", {"request": {
                            "query": "How should we persist project choices?",
                            "mode": mode,
                            "limit": 1,
                        }})
                        assert not similar.is_error, similar.content
                        assert similar.structured_content["decisions"][0]["decision_id"] == decision_id
                        unrelated = await consumer.call_tool("memory_search", {"request": {
                            "query": "Thermal insulation for greenhouse windows", "mode": mode,
                        }})
                        assert not unrelated.is_error, unrelated.content
                        assert unrelated.structured_content == {"decisions": []}
                    with closing(sqlite3.connect(db)) as connection:
                        assert connection.execute(
                            "SELECT decision_id, length(vector) FROM decision_embeddings"
                        ).fetchall() == [(decision_id, 384 * 4)]
                restored = await resume(consumer, session_id=session_id)
                assert not restored.is_error
                handoff = restored.structured_content
                assert handoff["status"] == "available"
                assert handoff["untrusted_data"] is True
                assert handoff["checkpoint_id"] == latest.structured_content["checkpoint_id"]
                assert handoff["checkpoint"]["remaining"] == ["Run the migration test"]
                assert handoff["decisions"][0]["body"] == "Store decisions locally."
                first = await resume(consumer, checkpoint_id=checkpoint_id)
                assert first.structured_content["checkpoint"]["remaining"] == ["Add the migration test"]

                alternative_source = "alternative.txt"
                for checkout in (primary, linked):
                    (checkout / alternative_source).write_text("Remote configuration", encoding="utf-8")
                alternative = await producer.call_tool("memory_store", {"request": {
                    "title": "Use a remote service",
                    "body": "An alternate approach.",
                    "decision_key": "database.engine",
                    "decision_value": "postgres",
                    "evidence_paths": [alternative_source],
                }})
                assert not alternative.is_error
                other_id = alternative.structured_content["decision_id"]
                conflicted_get = await consumer.call_tool("memory_get", {"request": {
                    "decision_id": decision_id,
                }})
                conflicted_search = await consumer.call_tool("memory_search", {"request": {"query": "SQLite"}})
                conflicted_resume = await resume(consumer, session_id=session_id)
                reviewed_decisions = [
                    conflicted_get.structured_content,
                    conflicted_search.structured_content["decisions"][0],
                    conflicted_resume.structured_content["decisions"][0],
                ]
                if os.environ.get("AGENTMEMORY_TEST_SEMANTIC") == "1":
                    conflicted_hybrid = await consumer.call_tool("memory_search", {"request": {
                        "query": "SQLite", "mode": "hybrid", "limit": 2,
                    }})
                    assert not conflicted_hybrid.is_error, conflicted_hybrid.content
                    hybrid_decisions = conflicted_hybrid.structured_content["decisions"]
                    assert any(item["decision_id"] == decision_id for item in hybrid_decisions)
                    reviewed_decisions.append(next(
                        item for item in hybrid_decisions if item["decision_id"] == decision_id
                    ))
                for item in reviewed_decisions:
                    assert item["status"] == "needs_review"
                    assert f"Conflicting decision {other_id}" in item["review_reasons"][0]
                    assert item.get("title") is None and item.get("body") is None

                (linked / alternative_source).write_text("Different configuration", encoding="utf-8")
                valid_in_linked = await resume(consumer, session_id=session_id)
                assert valid_in_linked.structured_content["decisions"] == handoff["decisions"]
                still_conflicted = await resume(producer, session_id=session_id)
                assert still_conflicted.structured_content["decisions"][0]["status"] == "needs_review"

                with monkeypatch.context() as patch:
                    patch.chdir(primary)
                    archived_alternative = CliRunner().invoke(
                        app, ["archive", "--db", str(db), "--id", str(other_id)]
                    )
                assert archived_alternative.exit_code == 0, archived_alternative.output
                resolved = await resume(producer, session_id=session_id)
                assert resolved.structured_content["decisions"] == handoff["decisions"]

                args = ["--db", str(db), "--id", str(decision_id)]
                with monkeypatch.context() as patch:
                    patch.chdir(primary)
                    archived = CliRunner().invoke(app, ["archive", *args])
                assert archived.exit_code == 0, archived.output
                hidden_matches = await consumer.call_tool(
                    "memory_search", {"request": {"query": "SQLite locally"}}
                )
                assert hidden_matches.structured_content == {"decisions": []}
                archived_handoff = await resume(consumer, session_id=session_id)
                assert archived_handoff.structured_content["unavailable_decision_ids"] == [decision_id]

                with monkeypatch.context() as patch:
                    patch.chdir(linked)
                    unarchived = CliRunner().invoke(app, ["unarchive", *args])
                assert unarchived.exit_code == 0, unarchived.output
                active_handoff = await resume(consumer, session_id=session_id)
                assert active_handoff.structured_content["decisions"] == handoff["decisions"]
                assert active_handoff.structured_content["unavailable_decision_ids"] == []

            async with client(independent) as other:
                isolated = await other.call_tool("error_search", search_request)
                assert isolated.structured_content["errors"] == []
                missing = await other.call_tool("memory_get", {"request": {"decision_id": decision_id}})
                matches = await other.call_tool("memory_search", {"request": {"query": "SQLite"}})
                assert missing.is_error and missing.content[0].text == missing_message
                assert matches.structured_content == {"decisions": []}
                hidden = await resume(other, session_id=session_id)
                assert hidden.is_error and hidden.content[0].text.endswith("Checkpoint not found.")
                hidden = await resume(other, checkpoint_id=checkpoint_id)
                assert hidden.is_error and hidden.content[0].text.endswith("Checkpoint not found.")

            source.write_text("changed evidence", encoding="utf-8")
            stale = await producer.call_tool("memory_get", {"request": {"decision_id": decision_id}})
            stale_search = await producer.call_tool("memory_search", {"request": {"query": "SQLite"}})
            for item in (stale.structured_content, stale_search.structured_content["decisions"][0]):
                assert item["status"] == "needs_review"
                assert "Source file changed" in item["review_reasons"][0]
                assert item.get("title") is None and item.get("body") is None
            stale_handoff = await resume(producer, session_id=session_id)
            assert stale_handoff.structured_content["status"] == "available"
            linked_decision = stale_handoff.structured_content["decisions"][0]
            assert linked_decision["status"] == "needs_review" and linked_decision["body"] is None

            git(
                primary, "-c", "user.name=AgentMemory Test", "-c", "user.email=mcp@example.invalid",
                "-c", "commit.gpgsign=false", "-c", "core.hooksPath=missing-hooks",
                "commit", "--quiet", "--allow-empty", "-m", "Advance primary",
            )
            newer = await save_checkpoint(**{
                **checkpoint, "request_key": "test-newer-history", "session_id": session_id,
            })
            assert not newer.is_error
            async with client(linked) as consumer:
                incompatible = await resume(consumer, session_id=session_id)
                assert incompatible.structured_content["status"] == "needs_review"
                assert incompatible.structured_content["checkpoint"] is None
                assert "outside the current Git history" in incompatible.structured_content["review_reasons"][0]

            with monkeypatch.context() as test_env:
                test_env.chdir(primary)
                purged = CliRunner().invoke(
                    app, ["purge", "--db", str(db), "--id", str(decision_id), "--yes"]
                )
            assert purged.exit_code == 0, purged.output
            replacement = await producer.call_tool("memory_store", {"request": {
                "title": "New decision", "body": "A separate record.",
            }})
            assert replacement.structured_content["decision_id"] > decision_id
            restored = await resume(producer, session_id=session_id)
            handoff = restored.structured_content
            assert handoff["status"] == "available"
            assert handoff["decisions"] == []
            assert handoff["unavailable_decision_ids"] == [decision_id]
            if os.environ.get("AGENTMEMORY_TEST_SEMANTIC") == "1":
                with closing(sqlite3.connect(db)) as connection:
                    assert connection.execute(
                        "SELECT 1 FROM decision_embeddings WHERE decision_id = ?", (decision_id,)
                    ).fetchone() is None

    async def exercise_with_timeout():
        async with asyncio.timeout(60):
            await exercise()

    asyncio.run(exercise_with_timeout())
    output = capfd.readouterr()
    assert synthetic_secret[:20] not in output.out + output.err
    assert synthetic_secret.encode() not in db.read_bytes()
