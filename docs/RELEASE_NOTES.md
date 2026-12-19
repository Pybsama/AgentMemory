# AgentMemory v0.3.1 — Reliable portable memory and export validation

Portable exports now check the same limits as the importer before publishing a file. A failed export leaves existing files untouched. The portable v1 format and SHA-256 calculation remain compatible.

- Use `agentmemory export --format portable --output bundle.json --json` to read record counts, skipped reviews, file creation status and the digest. Thanks to @k48561276-a11y for PR #157.
- Choose one of `--format`, `--plugin` or `--installed`. Conflicting options exit with code 2.
- A portable file can contain up to 5,000 combined records and 8 MiB of UTF-8 JSON. [Check field limits](https://github.com/emirhannavdar/AgentMemory/blob/v0.3.1/docs/database-backup.md#portable-v1-limits) before moving a large project. If a bundle exceeds a limit, keep the original database and make a private full backup.

## Upgrade after publication

Back up the database first. Include your custom `--db` if applicable. Run the diagnostic in a Git worktree.

```sh
uv tool install --upgrade agentmemory-local==0.3.1
agentmemory doctor --mcp --json
```

No database migration or Git rescan is required when upgrading from 0.3.0. The 16 MCP tools and snapshot format 11 are unchanged. For existing bundles, preview the import with `agentmemory import bundle.json --dry-run` before applying it. Review conflicts and duplicates before confirming.
