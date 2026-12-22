"""Optional Chromium regressions. Run with uv run --with playwright pytest tests/test_dashboard_browser.py."""

import os
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from threading import Thread

import pytest

from agentmemory.checkpoints import save_checkpoint
from agentmemory.database.store import register_git_project
from agentmemory.project import resolve_git_project
from agentmemory.dashboard.data import Dashboard
from agentmemory.dashboard.server import LocalServer
from agentmemory.storage import add_decision, initialize_storage


@pytest.fixture
def browser_page(tmp_path, tmp_path_factory, monkeypatch, request):
    require_browser = os.environ.get("AGENTMEMORY_REQUIRE_BROWSER") == "1"
    if require_browser:
        try:
            from playwright import sync_api as playwright
        except ImportError as error:
            pytest.fail(f"Playwright is required when AGENTMEMORY_REQUIRE_BROWSER=1: {error}")
    else:
        playwright = pytest.importorskip("playwright.sync_api")

    if not os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
            default_browsers = Path(os.environ["LOCALAPPDATA"]) / "ms-playwright"
        elif os.sys.platform == "darwin":
            default_browsers = Path.home() / "Library" / "Caches" / "ms-playwright"
        else:
            default_browsers = Path.home() / ".cache" / "ms-playwright"
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(default_browsers))
    browser_home = tmp_path_factory.mktemp("browser-home")
    for variable in ("LOCALAPPDATA", "HOME", "XDG_DATA_HOME"):
        monkeypatch.setenv(variable, str(browser_home))
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    memory = Dashboard(tmp_path, resolve_git_project(tmp_path), tmp_path / "ui.sqlite3")
    with closing(sqlite3.connect(memory.database)) as db, db:
        initialize_storage(db)
        project = register_git_project(db, memory.scope)
        for i in range(12):
            add_decision(db, project_id=project, title=f"Choice {i}", body="Test rationale")
        for value in ("sqlite", "redis"):
            add_decision(db, project_id=project, title=value, body="Jobs",
                         decision_key="queue", decision_value=value)
        save_checkpoint(
            db, project_id=project, request_key="demo", session_id=None, git_commit=None,
            payload=dict(objective="Review access", completed=[], remaining=["Recheck scope"],
                         blockers=[], decision_ids=[1]),
        )
        add_decision(db, project_id="project-b", title="Outside scope", body="Private")
    with LocalServer(memory, 0) as http, playwright.sync_playwright() as engine:
        binary = os.environ.get("CHROME_PATH") or engine.chromium.executable_path
        if not Path(binary).is_file():
            message = "Install Chromium with Playwright or set CHROME_PATH"
            if require_browser:
                pytest.fail(f"{message} (AGENTMEMORY_REQUIRE_BROWSER=1)")
            pytest.skip(message)
        browser = engine.chromium.launch(executable_path=binary)
        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        errors = []
        artifacts_dir = os.environ.get("AGENTMEMORY_BROWSER_ARTIFACTS")
        context = browser.new_context(locale="en-US")
        if artifacts_dir:
            context.tracing.start(screenshots=True, snapshots=True)
        failed = False
        try:
            page = context.new_page()
            page.set_default_timeout(10000)
            page.set_default_navigation_timeout(30000)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(f"http://{http.host}/#{http.token}", wait_until="domcontentloaded")
            page.wait_for_selector(".stats")
            yield page
            assert not errors
        except BaseException:
            failed = True
            if artifacts_dir:
                out = Path(artifacts_dir)
                out.mkdir(parents=True, exist_ok=True)
                safe_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in request.node.name)
                try:
                    page.evaluate("history.replaceState(null, '', '/')")
                    page.screenshot(path=str(out / f"{safe_name}.png"), full_page=True)
                except Exception:
                    pass
                try:
                    context.tracing.stop(path=str(out / f"{safe_name}-trace.zip"))
                except Exception:
                    pass
            raise
        finally:
            if artifacts_dir and not failed:
                try:
                    context.tracing.stop()
                except Exception:
                    pass
            context.close()
            browser.close()
            http.shutdown()
            thread.join()


def test_git_intelligence(browser_page, tmp_path):
    page = browser_page
    page.click('button:text("Discover this project")')
    page.wait_for_selector('text=Create a first commit to discover this project.')
    (tmp_path / "cache.py").write_text("import sqlite3")
    subprocess.run(["git","add","cache.py"],cwd=tmp_path,check=True)
    subprocess.run(["git","-c","user.name=Demo","-c","user.email=demo@example.org",
                    "-c","commit.gpgsign=false","commit","-qm","feat: cache"],cwd=tmp_path,check=True)
    page.click("#discovery")
    page.click('button:text("Scan project")')
    page.wait_for_selector(".gitRow",timeout=40000)
    page.click('button:text-is("Timeline")')
    page.locator(".gitRow").first.focus()
    page.keyboard.press("Enter")
    page.select_option('select[aria-label="Review action"]',"dismiss")
    page.click('button:text("Confirm review")')
    page.wait_for_selector(".gitRow")
    page.click("#theme")
    page.set_viewport_size(dict(width=375,height=820))
    page.click('button:text-is("Code map")')
    assert "cache.py" in page.inner_text(".gitRows")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_quick_start_and_agents(browser_page):
    page = browser_page
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    page.click('.onboarding button:text("Skip")')
    page.reload()
    page.wait_for_selector(".stats")
    assert not page.locator(".onboarding").count()
    page.focus("#guide")
    page.keyboard.press("Enter")
    page.click("#detail .primary")
    page.wait_for_selector(".agentRow")
    assert page.locator(".agentRow").count() == 4
    assert "ui.sqlite3" in page.inner_text(".scopeSummary")
    page.locator(".agentRow button").first.click()
    command = page.evaluate("navigator.clipboard.readText()")
    assert "--client codex" in command and "--db" in command and "ui.sqlite3" in command
    page.click('button:text("Copy search prompt")')
    assert "memory_search" in page.evaluate("navigator.clipboard.readText()")
    page.click('button:text("Check local MCP")')
    page.wait_for_selector(".agents .healthy[role=status]", timeout=45000)
    page.click("#theme")
    page.set_viewport_size(dict(width=375, height=820))
    page.click('.agents button:text("Refresh")')
    page.wait_for_selector(".agentRow")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_navigation_search_and_theme(browser_page):
    page = browser_page
    page.click("#theme")
    theme = page.get_attribute("html", "data-theme")
    page.click("#Decisions")
    page.click("#next")
    page.reload()
    page.wait_for_selector(".record")
    assert page.inner_text("#count") == "11–14 of 14"
    assert page.get_attribute("html", "data-theme") == theme
    page.click("#back")
    page.select_option("#filter", "conflict")
    assert page.locator(".record").count() == 2
    page.fill("#search", "redis")
    assert page.locator(".record").count() == 1
    assert "redis" not in page.url
    page.keyboard.press("Control+k")
    page.fill("#detail input", "Outside scope")
    assert page.locator(".commands button").count() == 0
    page.fill("#detail input", "Choice 11")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowUp")
    page.keyboard.press("Enter")
    page.wait_for_selector("#modal[open] #detail p")
    assert page.inner_text("#dialogTitle") == "Choice 11"
    page.keyboard.press("Escape")
    page.keyboard.press("Meta+k")
    page.wait_for_selector(".commands")
    page.fill("#detail input", "cache")
    page.keyboard.press("Escape")
    page.click("#projectPicker")
    page.fill("#detail input", "https://example.invalid/")
    page.click("#detail button[type=submit]")
    page.wait_for_selector("#message:not(:empty)")
    page.keyboard.press("Escape")
    page.click("#collapse")
    page.reload()
    page.wait_for_selector("#expand")
    page.click("#expand")
    for name in ("Overview", "Decisions", "Sessions", "Conflicts", "Errors", "Archive",
                 "health", "usage", "plugins", "agents", "storage", "settings"):
        page.click("#" + name)
        assert page.get_attribute("#" + name, "aria-current") == "page"
        assert not page.locator("dialog[open]").count()
    for width in (1920, 1440, 1280, 768, 375):
        page.set_viewport_size(dict(width=width, height=880))
        if width < 961:
            page.click("#expand")
        page.click("#Overview")
        page.wait_for_selector(".stats")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.click("#quick")
    page.keyboard.press("Escape")
    page.click("#expand")
    page.click("#collapse")
    assert not page.is_visible("#sidebar")


def test_edit_history_and_conflict(browser_page):
    page = browser_page
    page.click("#create")
    page.fill("#edit input", "Draft")
    page.keyboard.press("Escape")
    page.click("#keep")
    assert page.input_value("#edit input") == "Draft"
    page.mouse.click(2, 2)
    page.click("#accept")
    assert not page.locator("dialog[open]").count()
    page.click("#Decisions")
    page.locator(".record .row").filter(has_text="Choice 11").click()
    page.get_by_text("Edit decision", exact=True).click()
    page.fill("#edit input", "Changed")
    page.click("#edit [type=submit]")
    page.wait_for_selector("#detail p:text('Choice 11')")
    page.keyboard.press("Escape")
    page.click("#Conflicts")
    page.locator(".record .row").first.click()
    page.get_by_text("Keep redis and archive 1").click()
    page.click("#accept")
    page.wait_for_selector("text=No conflicts found")
    page.click("#Archive")
    page.locator(".record .row").click()
    page.get_by_text("Restore decision").click()
    page.wait_for_selector("#Decisions[aria-current]")


def test_errors_and_settings(browser_page):
    page = browser_page
    page.click("#Errors")
    page.click("#create")
    page.fill("#edit [name=title]", "File locked")
    page.fill("#edit [name=body]", "Close editor")
    page.click("#edit [type=submit]")
    page.locator(".more").click()
    page.get_by_text("Edit error").click()
    page.fill("#edit [name=body]", "Close all editors")
    page.click("#edit [type=submit]")
    page.wait_for_selector("#detail p:text('Close all editors')")
    page.get_by_text("Delete error").click()
    page.get_by_text("Delete permanently").click()
    page.wait_for_selector("text=No errors saved")
    page.click("#settings")
    page.fill("[name=archive_days]", "120")
    page.click("#Overview")
    page.click("#keep")
    page.get_by_text("Save preferences").click()
    page.wait_for_selector("#toast:text('Preferences saved')")
    page.reload()
    assert page.input_value("[name=archive_days]") == "120"


def test_copy_checkpoint_and_health_filters(browser_page):
    page = browser_page
    page.context.grant_permissions(["clipboard-write", "clipboard-read"])
    page.click(".resume")
    assert page.inner_text("#dialogTitle") == "Review access"
    page.wait_for_selector("#detail .gitDelta")
    checkpoint = page.locator("h3:text-is('Checkpoint ID') + p").inner_text()
    page.keyboard.press("Escape")
    assert page.locator(".resume").evaluate("el => document.activeElement === el")
    page.click(".handoff .copyPrompt")
    page.wait_for_selector("#toast:text('Resume prompt copied')")
    prompt = page.evaluate("navigator.clipboard.readText()")
    assert checkpoint in prompt and "session_resume" in prompt and "include_changes=true" in prompt
    assert "Recheck scope" not in prompt and page.url.split("#")[1].split("?")[0] not in prompt
    page.click("#health")
    page.select_option(".healthSummary select", "review")
    assert page.locator(".checkRow .warning").count() > 0
    assert page.locator(".checkRow .healthy").count() == 0
    page.select_option(".healthSummary select", "healthy")
    assert page.locator(".checkRow .healthy").count() > 0
    assert page.locator(".checkRow .warning").count() == 0


def test_copy_health_cli_command(browser_page):
    page = browser_page
    page.context.grant_permissions(["clipboard-write", "clipboard-read"])
    page.click("#health")
    copy = page.locator(".healthSummary .actions").get_by_role("button", name="Copy CLI command")
    copy.click()
    page.wait_for_selector("#toast:text-is('Copied')")
    assert page.evaluate("navigator.clipboard.readText()") == "agentmemory health --json"

    page.set_viewport_size(dict(width=375, height=820))
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.set_viewport_size(dict(width=1280, height=820))
    page.click("#theme")
    page.set_viewport_size(dict(width=375, height=820))
    page.evaluate("Object.defineProperty(navigator, 'clipboard', {value: undefined})")
    copy.click()
    field = page.get_by_role("textbox", name="Copy CLI command")
    assert field.input_value() == "agentmemory health --json"
    assert field.evaluate("el => el.selectionStart === 0 && el.selectionEnd === el.value.length")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_token_period_and_keyboard_on_chart(browser_page):
    page = browser_page
    page.route("**/api/usage", lambda route: route.fulfill(json={
        "git": True, "today": "2026-12-15", "days": 90,
        "rows": [dict(day="2026-12-05", tool="memory_get", calls=1,
                      reduced=1, before_bytes=400, sent_bytes=160)],
    }))
    page.click("#refresh")
    page.wait_for_selector(".curve")
    assert page.inner_text(".trend strong") == "60"
    page.locator(".point").last.focus()
    page.keyboard.press("ArrowLeft")
    assert "Dec 14" in page.inner_text(".point:focus .tip")
    page.select_option(".activity select", "7")
    assert "No MCP calls" in page.inner_text(".trend")
    page.select_option(".activity select", "30")
    assert page.locator(".point").count() == 30


def test_palette_60_result_overflow_hint(browser_page, tmp_path):
    page = browser_page

    # Seed 70 real decisions in the test SQLite database for exact 59/60/61/70 match boundaries.
    with closing(sqlite3.connect(tmp_path / "ui.sqlite3")) as db, db:
        project = register_git_project(db, resolve_git_project(tmp_path))
        for i in range(70):
            tags = ["zalpha"]
            if i < 61:
                tags.append("zexact61")
            if i < 60:
                tags.append("zexact60")
            if i < 59:
                tags.append("zexact59")
            add_decision(db, project_id=project, title=f"Record {i + 1:02d}", body=" ".join(tags))

    page.click("#refresh")
    page.wait_for_selector(".stats")

    # Open command palette (Ctrl+K) — empty query includes 70 decisions + page shortcuts (>60).
    page.keyboard.press("Control+k")
    page.wait_for_selector(".palette .commands")
    hint = page.locator(".palette .paletteHint[role=status]")
    assert page.locator(".palette .commands button").count() == 60
    assert hint.is_visible()
    assert "60" in hint.inner_text()

    # Exact 59 matches -> 59 buttons, hint hidden.
    search_box = page.locator('.palette input[type="search"]')
    search_box.fill("zexact59")
    assert page.locator(".palette .commands button").count() == 59
    assert hint.is_hidden()

    # Exact 60 matches -> 60 buttons, hint STILL hidden (boundary condition!).
    search_box.fill("zexact60")
    assert page.locator(".palette .commands button").count() == 60
    assert hint.is_hidden()

    # Exact 61 matches -> capped at 60 focusable buttons, hint visible and NOT focusable.
    search_box.fill("zexact61")
    assert page.locator(".palette .commands button").count() == 60
    assert hint.is_visible()
    assert hint.evaluate("el => el.tabIndex") < 0

    # Large match set (70) -> capped at 60, hint visible; narrowing clears hint.
    search_box.fill("zalpha")
    assert page.locator(".palette .commands button").count() == 60
    assert hint.is_visible()

    # Keyboard navigation still focuses first button and Escape closes cleanly.
    search_box.focus()
    page.keyboard.press("ArrowDown")
    assert page.locator(".palette .commands button").first.evaluate("el => document.activeElement === el")

    # Dark theme + mobile 375px viewport check without horizontal overflow.
    page.keyboard.press("Escape")
    assert not page.locator("dialog[open]").count()
    page.click("#theme")
    page.set_viewport_size(dict(width=375, height=820))
    page.keyboard.press("Control+k")
    page.wait_for_selector(".palette .commands")
    page.locator('.palette input[type="search"]').fill("zexact61")
    assert page.locator(".palette .paletteHint[role=status]").is_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.keyboard.press("Escape")


def test_copy_path_in_finding_details(browser_page, tmp_path):
    page = browser_page
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])

    relative_path = "src/notes caf\u00e9/\u6c7a\u5b9a file.py"
    file_path = tmp_path / relative_path
    file_path.parent.mkdir(parents=True)
    file_path.write_text("print('test')\n", encoding="utf-8")

    subprocess.run(["git", "add", relative_path], cwd=tmp_path, check=True)
    subprocess.run(
        [
            "git",
            "-c", "user.name=Demo",
            "-c", "user.email=demo@example.org",
            "-c", "commit.gpgsign=false",
            "commit", "-qm", "test: unicode path",
        ],
        cwd=tmp_path,
        check=True,
    )

    page.evaluate(
        """path => inspectFinding({
            id: "synthetic-finding",
            title: "Synthetic finding",
            path,
            review: "pending"
        })""",
        relative_path,
    )

    copy_button = page.get_by_role("button", name="Copy path")
    assert copy_button.count() == 1

    # Check mobile layout while the Unicode finding is open.
    page.set_viewport_size({"width": 375, "height": 820})
    assert copy_button.is_visible()

    button_bounds = copy_button.bounding_box()
    assert button_bounds is not None
    assert button_bounds["x"] >= 0
    assert button_bounds["x"] + button_bounds["width"] <= 375

    # Prepare the review draft before keyboard copying.
    review_action = page.locator('select[aria-label="Review action"]')
    assert review_action.is_visible()
    assert page.get_by_role("button", name="Confirm review").is_visible()

    review_action.select_option("decision")

    title_input = page.get_by_placeholder("Decision title or error")
    body_input = page.get_by_placeholder("Your rationale or verified solution")

    assert title_input.is_visible()
    assert body_input.is_visible()

    title_input.fill("Keep verified finding")
    body_input.fill("This is a review draft that must remain intact.")

    # Copy using keyboard activation.
    copy_button.focus()
    page.keyboard.press("Enter")

    assert page.evaluate("navigator.clipboard.readText()") == relative_path

    # Keyboard copying must preserve both review draft fields.
    assert title_input.input_value() == "Keep verified finding"
    assert body_input.input_value() == "This is a review draft that must remain intact."

    # Exercise the unavailable-clipboard fallback.
    page.evaluate(
        """Object.defineProperty(navigator, "clipboard", {
            configurable: true,
            value: undefined
        })"""
    )

    copy_button.click()

    fallback = page.locator('textarea[aria-label="Copy path"]')
    assert fallback.is_visible()
    assert fallback.input_value() == relative_path

    # Fallback copying must also preserve the review draft.
    assert title_input.input_value() == "Keep verified finding"
    assert body_input.input_value() == "This is a review draft that must remain intact."

    for invalid_path in (
        "",
        None,
        "/rooted/file.py",
        r"C:\private\file.py",
        r"\rooted\file.py",
        "../private/file.py",
        "nested/../private.py",
    ):
        page.evaluate(
            """path => inspectFinding({
                title: "Finding without a relative path",
                path,
                review: "accepted"
            })""",
            invalid_path,
        )
        assert page.get_by_role("button", name="Copy path").count() == 0
