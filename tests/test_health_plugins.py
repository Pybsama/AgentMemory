import json
import random
import sqlite3
from contextlib import closing
from http.client import HTTPConnection
from itertools import combinations
from pathlib import Path
from threading import Thread

import pytest
from typer.testing import CliRunner

from agentmemory import preferences
from agentmemory.cli import app
from agentmemory.dashboard import backups, schedule
from agentmemory.dashboard.data import Dashboard
from agentmemory.dashboard.server import LocalServer
from agentmemory.evidence import DecisionEvidence
from agentmemory.health.analyzer import analyze
from agentmemory.health.similarity import similar_pairs
from agentmemory.plugins import registry
from agentmemory.plugins.health_rules import matches
from agentmemory.plugins.loader import parse
from agentmemory.preferences import scope_key
from agentmemory.storage import add_decision, initialize_storage

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "plugins"


@pytest.fixture
def memory(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "registry_path", lambda: tmp_path / "plugins.db")
    monkeypatch.setattr(preferences, "settings_path", lambda: tmp_path / "preferences.db")
    monkeypatch.setattr(backups, "default_database_path", lambda: tmp_path / "local.db")
    return Dashboard(tmp_path, "sample", tmp_path / "memory.db")


def checks(memory):
    return {item["code"]: item for item in analyze(memory)["checks"]}


def test_health_json_is_scoped_and_read_only(memory):
    assert analyze(memory)["status"] == "unknown"
    assert not memory.database.exists()
    with closing(sqlite3.connect(memory.database)) as db, db:
        initialize_storage(db)
        for value in ("red", "green"):
            add_decision(db, project_id="sample", title="Sensitive title", body="color policy " + value,
                         decision_key="theme", decision_value=value)
        add_decision(db, project_id="other", title="Sensitive title", body="color policy white")
        add_decision(db, project_id="sample", title="Old", body="Private body")
        add_decision(db, project_id="sample", title="File", body="Check source",
                     evidence=DecisionEvidence("a" * 40, ()))
        db.execute("UPDATE decision_activity SET touched_at=0")
    before = memory.database.read_bytes()
    data = checks(memory)
    assert data["conflicts"]["count"] == 2
    assert data["similarity"]["count"] == 1
    assert data["archive"]["examples"] == [["4"]]
    assert data["evidence"]["examples"] == [["5"]]
    args = ["health", "--json", "--db", str(memory.database), "--project", "sample"]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0 and json.loads(result.output) == analyze(memory)
    assert "Sensitive" not in result.output and "Private" not in result.output
    assert str(memory.directory) not in result.output
    assert before == memory.database.read_bytes()


@pytest.mark.parametrize("outcome", ["violation", "review_required", "info", "unknown", "pass"])
def test_health_fail_on_violation(memory, monkeypatch, outcome):
    with closing(sqlite3.connect(memory.database)) as db, db:
        initialize_storage(db)
        add_decision(db, project_id="sample", title="Cache", body="Use SQLite")
    finding = dict(rule="cache", outcome=outcome, message="Review cache")
    monkeypatch.setattr("agentmemory.health.analyzer.evaluate_guardrails", lambda *a, **kw: [finding])
    runner = CliRunner()
    for flags in ([], ["--json"]):
        args = ["health", "--db", str(memory.database), "--project", "sample", *flags]
        default = runner.invoke(app, args)
        assert default.exit_code == 0 and "guardrail:cache" in default.stdout
        result = runner.invoke(app, [*args, "--fail-on-violation"])
        assert result.exit_code == (3 if outcome == "violation" else 0), result.output
        assert result.stdout == default.stdout
        if flags:
            assert json.loads(result.stdout) == analyze(memory)


def test_health_fail_on_violation_corrupt_database(memory):
    memory.database.write_bytes(b"damaged")
    result = CliRunner().invoke(app, ["health", "--db", str(memory.database), "--project", "sample",
                                      "--json", "--fail-on-violation"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["status"] == "critical"


def test_backup_states_legacy_and_corruption(memory, monkeypatch):
    with closing(sqlite3.connect(memory.database)) as db, db:
        db.execute("CREATE TABLE decisions(id INTEGER PRIMARY KEY, project_id TEXT, title TEXT, body TEXT)")
        db.execute("INSERT INTO decisions VALUES (1, 'sample', 'Old', 'Legacy')")
    assert analyze(memory)["status"] == "healthy"
    assert checks(memory)["backups"]["severity"] == "info"
    schedule.configure(memory, 24)
    assert checks(memory)["backups"]["severity"] == "warning"
    monkeypatch.setattr(backups, "copy_project", lambda *args: pytest.fail("Unexpected write"))
    with closing(sqlite3.connect(schedule._path(memory))) as db, db:
        db.execute("UPDATE policy SET state='failed'")
    assert analyze(memory)["status"] == "critical"
    memory.database.write_bytes(b"damaged")
    assert checks(memory)["database"]["severity"] == "critical"


def test_index_matches_exhaustive_pairs():
    rng = random.Random(41)
    words = [set(rng.sample(range(16), rng.randint(1, 13))) for _ in range(120)]
    items = [dict(id=str(i), title="", body=" ".join(map(str, w))) for i, w in enumerate(words)]
    count, examples, candidates, complete = similar_pairs(items)
    expected = sum(len(a & b) >= 2 and 2 * len(a & b) / (len(a) + len(b)) >= .7
                   for a, b in combinations(words, 2))
    assert complete and count == expected and candidates < 7140
    assert len({tuple(pair) for pair in examples}) == len(examples)


def test_multilingual_benchmark_fixture_reports_expected_pairs():
    import importlib.util

    script = Path(__file__).resolve().parents[1] / "benchmarks" / "health.py"
    spec = importlib.util.spec_from_file_location("agentmemory_bench_health", script)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    result = module.measure_multilingual()
    assert result["fixture"] == "multilingual"
    assert result["complete"] is True
    assert result["records"] == len(module.MULTILINGUAL_RECORDS)
    assert result["expected"] == len(module.EXPECTED_MULTILINGUAL_PAIRS)
    assert result["matched"] == result["expected"]
    assert result["missed"] == []
    assert result["unexpected"] == []


@pytest.mark.parametrize("raw", [
    b"invalid", b"x" * 16385, b"\xff", b'version=true', b'version=1\ntemplate="$command"',
    b'version=1\ntemplate="api_key=synthetic-test-value-42 $body"',
    b'version=2\ntype="export"\nname="../file"\ntemplate="$id"\ndescription="test"',
    b'version=2\nname="script"\ntype="python"\ndescription="test"\ncommand="test"',
])
def test_bad_plugins(raw):
    with pytest.raises(ValueError):
        parse(raw)


def test_rule_validation_and_matching():
    source = (EXAMPLES / "require-evidence.toml").read_bytes()
    for bad in [source.replace(b"false", b"1"), source.replace(b"warning", b"critical"),
                source.replace(b"equals", b"regex"), source + b'\nsql="SELECT 1"']:
        with pytest.raises(ValueError):
            parse(bad)
    item = dict(title="Title", body="Summary", key=None, commit=None)
    for field, value in [("title", "TITLE"), ("body", "summary"), ("has_key", False),
                         ("body_length", 6), ("age_days", 8), ("has_evidence", False)]:
        assert matches(dict(field=field, value=value), item, 9)
    assert not matches(dict(field="age_days", value=1), item, None)


def test_require_decision_key_example_matches_only_missing_keys():
    spec = parse((EXAMPLES / "require-decision-key.toml").read_bytes())
    assert spec["name"] == "require-decision-key"
    rule = spec["rule"]
    assert rule["severity"] == "info"
    assert matches(rule, {"key": None}, None)
    assert not matches(rule, {"key": "date-formatting"}, None)


def test_review_todos_example_matches_body_only():
    spec = parse((EXAMPLES / "review-todos.toml").read_bytes())
    assert spec["name"] == "review-todos"
    assert spec["type"] == "health-rule"
    rule = spec["rule"]
    assert rule["severity"] == "info"
    assert matches(rule, dict(
        title="Review cache invalidation",
        body="TODO: confirm the cache invalidation strategy.",
        key=None,
        commit=None,
    ), None)
    assert matches(rule, dict(
        title="Review cache invalidation",
        body="todo: confirm the cache invalidation strategy.",
        key=None,
        commit=None,
    ), None)
    assert not matches(rule, dict(
        title="TODO: review cache invalidation",
        body="The cache invalidation strategy has been confirmed.",
        key=None,
        commit=None,
    ), None)


@pytest.mark.parametrize(("name", "kind"), [
    ("require-evidence", "health-rule"),
    ("guardrail-no-redis", "guardrail"),
    ("decision-summary", "export"),
])
def test_plugin_validate_json(name, kind):
    args = ["plugin", "validate", str(EXAMPLES / f"{name}.toml")]
    runner = CliRunner()
    result = runner.invoke(app, [*args, "--json"])
    assert result.exit_code == 0
    assert json.loads(result.output) == {"valid": True, "name": name, "type": kind, "version": 2}
    assert runner.invoke(app, args).output == f"Valid {kind} plugin (v2)\n"


def test_plugin_validate_json_legacy_export(tmp_path):
    path = tmp_path / "private.toml"
    path.write_text('version = 1\ntemplate = "$title"', encoding="utf-8")
    result = CliRunner().invoke(app, ["plugin", "validate", str(path), "--json"])
    assert result.exit_code == 0
    assert json.loads(result.output) == {"valid": True, "name": None, "type": "export", "version": 1}


@pytest.mark.parametrize("case", ["missing", "malformed", "secret", "wrong-outcome"])
def test_plugin_validate_json_invalid(tmp_path, case):
    path = tmp_path / "private-input.toml"
    if case == "malformed":
        path.write_bytes(b"private-input = [")
    elif case == "secret":
        path.write_bytes(b'version = 1\ntemplate = "password=private-input-value $title"')
    elif case == "wrong-outcome":
        data = (EXAMPLES / "guardrail-no-redis.toml").read_bytes()
        path.write_bytes(data.replace(b'"review_required"', b'["private-input"]'))
    result = CliRunner().invoke(app, ["plugin", "validate", str(path), "--json"])
    assert result.exit_code == 2
    error = json.loads(result.output)
    assert set(error) == {"valid", "error"}
    assert error["valid"] is False and error["error"]
    assert "private-input" not in result.output and str(tmp_path) not in error["error"]


def test_plugin_list_json(memory):
    runner = CliRunner()
    opts = ["--project", memory.scope, "--db", str(memory.database)]
    args = ["plugin", "list", *opts]
    assert runner.invoke(app, args).output == "No project plugins installed.\n"
    assert json.loads(runner.invoke(app, [*args, "--json"]).output) == []
    path = str(EXAMPLES / "decision-summary.toml")
    assert runner.invoke(app, ["plugin", "install", path, *opts]).exit_code == 0
    assert runner.invoke(app, args).output == "decision-summary  export  disabled\n"
    for enabled in (False, True):
        if enabled:
            assert runner.invoke(app, ["plugin", "enable", "decision-summary", *opts]).exit_code == 0
        result = runner.invoke(app, [*args, "--json"])
        assert result.exit_code == 0
        assert json.loads(result.output) == [{
            "name": "decision-summary", "type": "export", "enabled": enabled,
            "description": "One heading and rationale per decision.", "version": 2,
        }]
    with closing(sqlite3.connect(registry.registry_path())) as db, db:
        db.execute("UPDATE plugins SET data=?", (b"broken",))
    invalid, = json.loads(runner.invoke(app, [*args, "--json"]).output)
    assert invalid["type"] == "invalid" and invalid["version"] is None and not invalid["enabled"]


@pytest.mark.parametrize("description", ["Uses /home/private/file", r"Uses C:\Users\private\file"])
def test_plugin_list_json_omits_local_paths(memory, description):
    data = (EXAMPLES / "decision-summary.toml").read_bytes()
    data = data.replace(b"One heading and rationale per decision.", description.replace("\\", "\\\\").encode())
    registry.change(scope_key(memory.database, memory.scope), "install", data=data)
    args = ["plugin", "list", "--json", "--project", memory.scope, "--db", str(memory.database)]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0
    assert json.loads(result.output)[0]["description"] == "[redacted]"
    assert "private" not in result.output


def test_cli_template_lifecycle(memory):
    runner = CliRunner()
    opts = ["--project", memory.scope, "--db", str(memory.database)]
    memory.write("add", dict(title="Local", body="Reason"))
    path = str(EXAMPLES / "decision-summary.toml")
    assert runner.invoke(app, ["plugin", "validate", path]).exit_code == 0
    assert runner.invoke(app, ["plugin", "install", path, *opts]).exit_code == 0
    assert runner.invoke(app, ["plugin", "install", path, *opts]).exit_code != 0
    assert "disabled" in runner.invoke(app, ["plugin", "list", *opts]).output
    target = memory.directory / "out.txt"
    export = ["export", "--installed", "decision-summary", "--output", str(target), *opts]
    assert runner.invoke(app, export).exit_code != 0 and not target.exists()
    for action in ("enable", "disable", "remove"):
        args = ["plugin", action, "decision-summary", *opts]
        if action == "remove":
            assert runner.invoke(app, args).exit_code != 0
            args.append("--yes")
        assert runner.invoke(app, args).exit_code == 0
        if action == "enable":
            assert runner.invoke(app, export).exit_code == 0
            assert "Reason" in target.read_text(encoding="utf-8")
    assert not registry.installed(scope_key(memory.database, memory.scope))


def test_dashboard_auth_rules_and_isolation(memory):
    memory.write("add", dict(title="Local", body="Reason"))
    with LocalServer(memory, 0) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        headers = {"Content-Type": "application/json", "Origin": "http://" + server.host}

        def request(fields=None, path="plugins"):
            with closing(HTTPConnection(server.host, timeout=5)) as client:
                body = json.dumps(fields) if fields else None
                client.request("POST" if body else "GET", "/api/" + path, body, headers)
                response = client.getresponse()
                return response.status, json.loads(response.read())

        try:
            assert request()[0] == request(path="health")[0] == 403
            headers["X-AgentMemory"] = server.token
            for name in ("require-evidence", "decision-summary"):
                text = (EXAMPLES / (name + ".toml")).read_text(encoding="utf-8")
                assert request(dict(action="install", toml=text))[0] == 200
                assert request(dict(action="enable", name=name))[0] == 200
            assert request(dict(action="remove", name="require-evidence"))[0] == 400
            assert request(dict(action="install", path="private.toml"))[0] == 400
            assert "Reason" in request(dict(action="export", name="decision-summary"))[1]["content"]
            assert request(path="health")[1] == analyze(memory)
            assert checks(memory)["rule:require-evidence"]["count"] == 1
            assert not registry.installed(scope_key(memory.database, "other"))
            with closing(sqlite3.connect(registry.registry_path())) as db, db:
                db.execute("UPDATE plugins SET data=? WHERE name='decision-summary'", (b"broken",))
            assert checks(memory)["rule:require-evidence"]["count"] == 1
            assert checks(memory)["plugins"]["severity"] == "warning"
            assert request(dict(action="remove", name="require-evidence", confirm=True))[0] == 200
        finally:
            server.shutdown()
            thread.join()


def test_guardrail_no_momentjs_example_matches_only_javascript_moment(tmp_path, monkeypatch):
    import subprocess

    from agentmemory.plugins.guardrails import evaluate_guardrails
    from agentmemory.project import resolve_git_project

    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.setattr(registry, "registry_path", lambda: tmp_path / "plugins.db")
    dash = Dashboard(tmp_path, resolve_git_project(tmp_path), tmp_path / "memory.db")
    scope = scope_key(dash.database, dash.scope)
    registry.change(scope, "install", data=(EXAMPLES / "guardrail-no-momentjs.toml").read_bytes())
    registry.change(scope, "enable", "guardrail-no-momentjs")

    def outcome(path, dependency):
        manifest = {"kind": "manifest", "path": path, "dependencies": [dependency]}
        snapshot = {"state": "current", "items": [manifest]}
        result, = evaluate_guardrails(dash, snapshot=snapshot, include_passing=True)
        return result["outcome"]

    assert outcome("package.json", "moment") == "review_required"
    assert outcome("package.json", "moment-timezone") == "pass"
    assert outcome("pyproject.toml", "moment") == "pass"


def test_guardrail_plugin_validation_and_safety():
    dep_spec = parse((EXAMPLES / "guardrail-no-redis.toml").read_bytes())
    assert dep_spec["type"] == "guardrail"
    assert dep_spec["guardrail"]["kind"] == "dependency"
    assert dep_spec["guardrail"]["dependency"] == "redis"

    boundary_spec = parse((EXAMPLES / "guardrail-ui-db-boundary.toml").read_bytes())
    assert boundary_spec["type"] == "guardrail"
    assert boundary_spec["guardrail"]["kind"] == "boundary"
    assert boundary_spec["guardrail"]["scope"] == "module"

    bad_samples = [
        # Overly broad globs
        b'version=2\nname="g"\ntype="guardrail"\ndescription="d"\n[guardrail]\nkind="boundary"\nsource="**"\ntarget="src/db/**"\noutcome="violation"\nmessage="m"',
        b'version=2\nname="g"\ntype="guardrail"\ndescription="d"\n[guardrail]\nkind="boundary"\nsource="src/ui/**"\ntarget="*"\noutcome="violation"\nmessage="m"',
        # Path traversal
        b'version=2\nname="g"\ntype="guardrail"\ndescription="d"\n[guardrail]\nkind="boundary"\nsource="../ui/**"\ntarget="src/db/**"\noutcome="violation"\nmessage="m"',
        # Invalid outcome
        b'version=2\nname="g"\ntype="guardrail"\ndescription="d"\n[guardrail]\nkind="dependency"\ndependency="redis"\noutcome="block"\nmessage="m"',
        # Secret in message
        b'version=2\nname="g"\ntype="guardrail"\ndescription="d"\n[guardrail]\nkind="dependency"\ndependency="redis"\noutcome="info"\nmessage="api_key=synthetic-test-value-42"',
        # Unknown key / executable field
        b'version=2\nname="g"\ntype="guardrail"\ndescription="d"\n[guardrail]\nkind="dependency"\ndependency="redis"\noutcome="info"\nmessage="m"\ncommand="echo hi"',
        # Non-positive decision_id
        b'version=2\nname="g"\ntype="guardrail"\ndescription="d"\n[guardrail]\nkind="dependency"\ndependency="redis"\noutcome="info"\nmessage="m"\ndecision_id=0',
    ]
    for raw in bad_samples:
        with pytest.raises(ValueError):
            parse(raw)


def test_guardrails_end_to_end_health_preflight_diff_and_mcp(tmp_path, monkeypatch):
    import subprocess

    from agentmemory.git_intelligence.preflight.diff_service import analyze_diff
    from agentmemory.git_intelligence.preflight.service import analyze as preflight_analyze
    from agentmemory.git_intelligence.service import scan
    from agentmemory.project import resolve_git_project

    monkeypatch.setattr(registry, "registry_path", lambda: tmp_path / "plugins.db")
    monkeypatch.setattr(preferences, "settings_path", lambda: tmp_path / "preferences.db")
    monkeypatch.setattr(backups, "default_database_path", lambda: tmp_path / "local.db")

    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        return subprocess.run(
            ["git", *args],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        )

    git("init")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.com")
    (repo / "apps" / "api").mkdir(parents=True)
    (repo / "apps" / "web").mkdir(parents=True)
    (repo / "src" / "ui").mkdir(parents=True)
    (repo / "src" / "db").mkdir(parents=True)
    (repo / "apps" / "api" / "pyproject.toml").write_text(
        '[project]\nname = "api"\ndependencies = ["httpx>=0.27"]\n', encoding="utf-8"
    )
    (repo / "apps" / "web" / "package.json").write_text(
        '{"name": "web", "dependencies": {"redis": "^4.0.0"}}\n', encoding="utf-8"
    )
    (repo / "src" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "ui" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "db" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "db" / "store.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo / "src" / "ui" / "view.py").write_text("from src.db import store\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "initial")

    db_path = tmp_path / "memory.db"
    git_scope = resolve_git_project(repo)
    dash = Dashboard(repo, git_scope, db_path)
    dash.write("add", dict(title="Use local SQLite only", body="Avoid Redis in Python services."))

    scope = scope_key(db_path, git_scope)
    dep_toml = (
        'version = 2\n'
        'name = "no-py-redis"\n'
        'type = "guardrail"\n'
        'description = "Block Redis in apps/api Python service."\n'
        '[guardrail]\n'
        'kind = "dependency"\n'
        'ecosystem = "python"\n'
        'package = "apps/api"\n'
        'dependency = "redis"\n'
        'decision_id = 1\n'
        'outcome = "review_required"\n'
        'message = "Review against Decision #1 before adding Redis."\n'
    ).encode("utf-8")
    registry.change(scope, "install", data=dep_toml)
    registry.change(scope, "enable", "no-py-redis")

    boundary_toml = (EXAMPLES / "guardrail-ui-db-boundary.toml").read_bytes()
    registry.change(scope, "install", data=boundary_toml)
    registry.change(scope, "enable", "guardrail-ui-db-boundary")

    # 1. Before Git scan: both guardrails must report unknown (never false pass).
    pre_health = {c["code"]: c for c in analyze(dash)["checks"]}
    assert pre_health["guardrail:no-py-redis"]["outcome"] == "unknown"
    assert pre_health["guardrail:no-py-redis"]["severity"] == "unknown"
    assert pre_health["guardrail:guardrail-ui-db-boundary"]["outcome"] == "unknown"

    # 2. After Git scan: npm redis in apps/web must NOT trigger python apps/api rule; boundary triggers violation.
    scan(dash)
    post_health = {c["code"]: c for c in analyze(dash)["checks"]}
    assert post_health["guardrail:no-py-redis"]["outcome"] == "pass"
    assert post_health["guardrail:no-py-redis"]["severity"] == "healthy"
    assert post_health["guardrail:no-py-redis"]["decision_id"] == 1
    assert post_health["guardrail:guardrail-ui-db-boundary"]["outcome"] == "violation"
    assert post_health["guardrail:guardrail-ui-db-boundary"]["severity"] == "warning"

    # 3. File-scoped preflight surfaces boundary violation for src/ui/view.py.
    pf = preflight_analyze(dash, "preflight", files=["src/ui/view.py"])
    pf_guardrails = [i for i in pf["items"] if i.get("kind") == "guardrail"]
    assert len(pf_guardrails) == 1
    assert pf_guardrails[0]["rule"] == "guardrail-ui-db-boundary"
    assert pf_guardrails[0]["outcome"] == "violation"

    # 4. Staged diff adding redis to apps/api/pyproject.toml triggers no-py-redis once (no duplicates) and fits 1024B.
    (repo / "apps" / "api" / "pyproject.toml").write_text(
        '[project]\nname = "api"\ndependencies = ["httpx>=0.27", "redis>=5"]\n', encoding="utf-8"
    )
    git("add", "apps/api/pyproject.toml")
    diff_res = analyze_diff(dash, target="staged", budget=1024)
    assert len(json.dumps(diff_res, indent=2).encode("utf-8")) <= 1024
    diff_guardrails = [i for i in diff_res["items"] if i.get("kind") == "guardrail"]
    assert len(diff_guardrails) == 1
    assert diff_guardrails[0]["rule"] == "no-py-redis"
    assert diff_guardrails[0]["outcome"] == "review_required"
    assert diff_guardrails[0]["decision_id"] == 1

    # 5. Malformed staged manifest must report unknown rather than silently passing.
    (repo / "apps" / "api" / "pyproject.toml").write_text("[project\n", encoding="utf-8")
    git("add", "apps/api/pyproject.toml")
    bad_diff = analyze_diff(dash, target="staged")
    bad_guardrails = [i for i in bad_diff["items"] if i.get("kind") == "guardrail"]
    assert any(g["rule"] == "no-py-redis" and g["outcome"] == "unknown" for g in bad_guardrails)
