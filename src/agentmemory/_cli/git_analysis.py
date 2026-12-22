from typing import Annotated

import typer

from ..git_intelligence.architecture.diff import compare_architecture
from ..git_intelligence.architecture.service import analyze as analyze_architecture
from ..git_intelligence.branches import DEFAULT_BRANCH_LIMIT, DEFAULT_COMMIT_LIMIT, MAX_BRANCH_LIMIT, MAX_COMMIT_LIMIT, preview_branches
from ..git_intelligence.decision_links.service import change
from ..git_intelligence.dependency_history import analyze_dependency_history
from ..git_intelligence.preflight.diff_service import analyze_diff
from ..git_intelligence.preflight.ranking import fit
from ..git_intelligence.preflight.service import analyze
from .context import DatabaseOption
from .git import Json, run
from .git_packages import git

ByteBudget = Annotated[int | None, typer.Option("--byte-budget", min=1024, max=32768)]
Files = Annotated[list[str], typer.Option("--file")]
Depth = Annotated[int, typer.Option(min=1, max=2)]
Budget = Annotated[int | None, typer.Option("--budget", min=1024, max=32768)]


@git.command()
def branches(
    limit: Annotated[
        int, typer.Option("--limit", min=1, max=MAX_COMMIT_LIMIT, help="Max commits to inspect per local branch.")
    ] = DEFAULT_COMMIT_LIMIT,
    max_branches: Annotated[
        int, typer.Option("--max-branches", min=1, max=MAX_BRANCH_LIMIT, help="Max other local branches to inspect.")
    ] = DEFAULT_BRANCH_LIMIT,
    only_diverged: Annotated[
        bool, typer.Option("--only-diverged", help="Show only branches with commits outside HEAD.")
    ] = False,
    db: DatabaseOption = None,
    as_json: Json = False,
):
    """Preview commits unique to other local refs/heads branches without changing the saved scan."""
    run(
        db,
        as_json,
        lambda m: preview_branches(m, limit=limit, max_branches=max_branches, only_diverged=only_diverged),
    )


@git.command()
def architecture(
    db: DatabaseOption = None,
    package: str = "",
    compare: bool = typer.Option(False, "--compare", help="Compare the current saved scan against the previous scan."),
    budget: Budget = None,
    as_json: Json = False,
):
    """Inspect package, module and inferred layer relationships from the saved scan."""
    if compare:
        run(db, as_json, lambda m: compare_architecture(m, package=package, budget=budget))
        return
    run(db, as_json, lambda m: analyze_architecture(m, package=package, budget=budget))


@git.command("dependency-history")
def dependency_history(
    dependency: str = typer.Argument(..., help="Dependency name to trace across scanned manifest history."),
    db: DatabaseOption = None,
    byte_budget: ByteBudget = None,
    as_json: Json = False,
):
    """Show chronological manifest events for one dependency from the saved scan."""
    run(db, as_json, lambda m: analyze_dependency_history(m, dependency, budget=byte_budget))


@git.command()
def preflight(
    file: Annotated[list[str] | None, typer.Option("--file")] = None,
    staged: bool = typer.Option(False, "--staged", help="Inspect staged index changes."),
    working_tree: bool = typer.Option(False, "--working-tree", help="Inspect tracked working-tree changes."),
    base: str | None = typer.Option(None, "--base", help="Inspect committed changes since a local base ref."),
    include_risk: bool = typer.Option(True, "--include-risk/--no-include-risk", help="Include historical risk in diff preflight."),
    db: DatabaseOption = None,
    depth: Depth = 1,
    byte_budget: ByteBudget = None,
    as_json: Json = False,
    explain: bool = typer.Option(
        False, "--explain", help="Include item priority tiers and count-only budget omission metadata."
    ),
    fail_on_violation: bool = typer.Option(
        False, "--fail-on-violation", help="Exit with code 3 when any Decision Guardrail reports a violation."
    ),
):
    """Review decisions, historical evidence, reintroductions and tests before editing or committing."""
    diff_modes = [
        name
        for name, enabled in (("staged", staged), ("working_tree", working_tree), ("base", base is not None))
        if enabled
    ]
    if len(diff_modes) > 1:
        typer.echo("Choose only one of --staged, --working-tree, or --base.", err=True)
        raise typer.Exit(2)
    if diff_modes and file:
        typer.echo("Do not combine --file with --staged, --working-tree, or --base.", err=True)
        raise typer.Exit(2)
    if not diff_modes and not file:
        typer.echo("Provide --file PATH or one of --staged, --working-tree, or --base REF.", err=True)
        raise typer.Exit(2)

    violation = False

    def execute(memory):
        nonlocal violation
        # A budget can omit even the highest-ranked finding. Inspect the same
        # snapshot we print, deferring truncation only when the flag is set.
        budget = None if fail_on_violation else byte_budget
        defer_explain = fail_on_violation and byte_budget is not None
        if diff_modes:
            report = analyze_diff(
                memory, target=diff_modes[0], base_ref=base or "", depth=depth,
                include_risk=include_risk, budget=budget,
                explain=explain and not defer_explain,
            )
        else:
            report = analyze(
                memory, "preflight", files=file, depth=depth, budget=budget,
                explain=explain and not defer_explain,
            )
        if fail_on_violation:
            violation = any(
                item["kind"] == "guardrail" and item.get("outcome") == "violation"
                for item in report["items"]
            )
            if byte_budget is not None:
                return fit(report, byte_budget, explain=explain)
        return report

    run(db, as_json, execute)
    if violation:
        raise typer.Exit(3)


@git.command()
def risk(
    file: Files,
    db: DatabaseOption = None,
    depth: Depth = 1,
    byte_budget: ByteBudget = None,
    as_json: Json = False,
):
    """Estimate historical review priority per file and show the supporting evidence."""
    run(db, as_json, lambda m: analyze(m, "risk", files=file, depth=depth, budget=byte_budget))


@git.command()
def impact(file: Files, db: DatabaseOption = None, depth: Depth = 1, as_json: Json = False):
    """Inspect potential dependents, test hints and historical co-changes."""
    run(db, as_json, lambda m: analyze(m, "impact", files=file, depth=depth))


@git.command()
def onboarding(
    db: DatabaseOption = None,
    package: str = "",
    byte_budget: ByteBudget = None,
    as_json: Json = False,
):
    """Read project or workspace context for a new session."""
    run(db, as_json, lambda m: analyze(m, "onboarding", package=package, budget=byte_budget))


@git.command()
def hotspots(db: DatabaseOption = None, as_json: Json = False):
    """Rank files by change count in the saved window."""
    run(db, as_json, lambda m: analyze(m, "hotspots"))


@git.command()
def cochange(file: Files, db: DatabaseOption = None, as_json: Json = False):
    """Show frequently co-edited paths."""
    run(db, as_json, lambda m: analyze(m, "cochange", files=file))


@git.command()
def decisions(
    db: DatabaseOption = None,
    file: str | None = None,
    commit: str | None = None,
    decision_id: int | None = None,
    impact: bool = typer.Option(
        False,
        "--impact",
        help="Include read-only post-decision historical impact summary from the saved scan.",
    ),
    byte_budget: ByteBudget = None,
    as_json: Json = False,
):
    """Filter active decision evidence by path, commit or ID."""
    run(
        db,
        as_json,
        lambda m: analyze(
            m,
            "decisions",
            files=[file] if file is not None else [],
            commit=commit,
            decision_id=decision_id,
            budget=byte_budget,
            include_impact=impact,
        ),
    )


@git.command()
def evidence(
    action: str,
    db: DatabaseOption = None,
    decision_id: int | None = None,
    error_id: int | None = None,
    commit: str | None = None,
    file: str | None = None,
    as_json: Json = False,
):
    """Add or remove a decision/commit, decision/error or error/file link."""
    run(
        db,
        as_json,
        lambda m: change(
            m, action=action, decision_id=decision_id, error_id=error_id, commit=commit, file=file
        ),
    )
