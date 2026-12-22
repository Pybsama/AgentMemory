"""Expected MCP interface for isolated source and artifact checks (stdlib only)."""

EXPECTED_TOOLS = frozenset({
    "memory_store", "memory_get", "memory_search", "session_checkpoint", "session_resume",
    "error_store", "error_search", "git_overview", "git_findings", "git_explain",
    "git_preflight", "git_diff_preflight", "git_onboarding", "git_architecture",
    "git_architecture_diff", "git_dependency_history", "git_decisions",
})


def verify_mcp_doctor(output: str) -> None:
    expected = f"All {len(EXPECTED_TOOLS)} required tools are available."
    if not any(line.startswith("[PASS] MCP stdio") and expected in line for line in output.splitlines()):
        raise RuntimeError(f"Expected a passing MCP stdio check with {len(EXPECTED_TOOLS)} tools.\n{output}")
