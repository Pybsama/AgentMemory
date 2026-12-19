# Back up and restore the memory database

## One project from the dashboard

Open **Storage & backups** below the record list. The usage table counts current decisions (including archived records), revisions, checkpoints, error records and cached vectors. Sizes cover the decision titles and bodies, checkpoint payloads, error and solution text, and vector bytes. SQLite pages, indexes, metadata and sidecars add overhead. Each backup entry shows its actual file size.

1. Choose **Create project backup**. AgentMemory reads a consistent project snapshot, copies the Git binding and associated records into a new database, rebuilds its search index and checks integrity before publishing the file.
2. Select **Restore copy** next to a snapshot. The panel displays the path to a new standalone SQLite file. The running dashboard continues using its original database.
3. In the same Git worktree, open the copy with `agentmemory dashboard --db "<restored path>"`. For a named scope, include the original `--project NAME`. Point other clients to the restored path only after reviewing it.

The backup list is scoped to the original database path and project identity. Reopen the dashboard with those settings to restore even if the original file is missing. Files live under the user's AgentMemory data directory in `backups/<scope>/`. The panel shows the exact directory. Keep these plaintext snapshots private. They include historical content and persist after later edits or purges. Backups on the same disk are vulnerable to device loss.

## Automatic project backups

Open **Storage & backups → Automatic backups**. Select **Hourly**, **Daily** or **Weekly** and choose **Save schedule**. Scheduling starts off. The first save attempts a snapshot immediately. Select **Off** and save to stop future runs and keep existing copies.

The interval is 1, 24 or 168 elapsed hours after the last successful automatic copy. Manual copies leave the schedule unchanged. Reopen the panel to see the most recent success, next attempt and any failure. Empty projects and failed snapshots retry after five minutes. A failed copy never triggers rotation.

The dashboard server and MCP stdio server check at startup and every minute while running. Restart older servers after upgrading. When both are stopped, one overdue backup runs on the next launch. No operating-system task is installed. Named projects opened with `--project` need their dashboard server running since MCP uses Git identity.

The local `schedule.db` in the project backup directory coordinates concurrent processes. The schedule belongs to the original project and database path. A restored copy starts with scheduling off. Only the latest seven successful managed snapshots are retained under normal operation. Manual backups and restored copies are excluded from rotation. If rotation fails, check directory permissions. Cleanup retries after the next successful snapshot.

## All projects from the CLI

Use `backup` to take a snapshot of the entire shared SQLite database.

```powershell
uv run agentmemory backup --db .\memory.sqlite3 --output .\memory-backup.sqlite3
```

The backup contains all projects, including decision revisions, archives, Git and file evidence, session checkpoints, the FTS5 search index, and any cached decision vectors. The SQLite online backup API includes committed changes still in the write-ahead log (WAL) while the database is open. Keep the resulting backup file in a private location. Backups made before a purge can still contain the purged records. [SQLite Online Backup API](https://sqlite.org/backup.html)

Restore to a new file, then point the CLI or MCP server at that file.

```powershell
uv run agentmemory restore --from .\memory-backup.sqlite3 --db .\restored.sqlite3
uv run agentmemory search --db .\restored.sqlite3 --project project-a --query SQLite
```

Both commands use `AGENTMEMORY_DB` or the standard database path when `--db` is omitted. For `backup`, that path is the source. For `restore`, it is the destination. Choose a destination whose parent directory already exists on a filesystem that supports hard links. Both commands check SQLite integrity and foreign keys before publishing the copy and refuse to overwrite an existing destination.

Restoring preserves Git project registrations as saved. Automatic project lookup still depends on the original Git directory path and filesystem identity. Copying the database to a different machine or opening a different clone does not rebind those registrations.

<a id="portable-memory-export-and-import-source-checkout"></a>

## Portable memory export and import

When moving curated decisions and Error Memory between independent clones, machines, or named projects without copying raw SQLite files or local Git paths, use the versioned portable format:

```sh
agentmemory export --format portable --output ./portable-memory.json
agentmemory import ./portable-memory.json --dry-run --json
agentmemory import ./portable-memory.json --yes
```

Existing `--format jsonl` and `--format markdown` exports remain unchanged for backward compatibility.

### Portable v1 limits

The importer accepts at most 5,000 decisions and error records combined. The entire UTF-8 file, including metadata, indentation and the final newline, must fit in 8 MiB (8,388,608 bytes). Unicode characters can occupy multiple bytes.

| Field | Maximum characters after trimming |
| --- | ---: |
| Decision title | 512 |
| Decision body | 32,768 |
| Error message | 1,024 |
| Solution | 4,096 |

These fields must contain non-whitespace text. Supply both a decision key and value or omit both. Keys use up to 64 letters, digits, dots, underscores or hyphens, starting with a letter or digit. Values allow up to 128 characters after normalization.

Starting with 0.3.1, an invalid or oversized export exits with code 2 before creating a file. AgentMemory never truncates records to fit. Existing destinations remain untouched. Choose only one of `--format`, `--plugin` or `--installed`. For a full local copy, use `agentmemory backup --output ./full.sqlite3` with the same `--db` if applicable. This copies the **entire database**, potentially including other projects. Keep it private.

For bundles produced by earlier releases, run `agentmemory import ./portable-memory.json --dry-run` before relying on the file. Keep the source database until the destination has been checked.

### Export summaries (0.3.1)

Add `--json` to read a summary on stdout without changing the file written to `--output`:

```sh
agentmemory export --format portable --output ./new-bundle.json --json
```

The summary reports `format` (`markdown`, `jsonl`, `plugin`, `installed` or `portable`), `decisions`,
`skipped_review` and `created`. Portable exports also report `schema_version`, `errors` (Error Memory
count) and the full SHA-256 `digest` stored in the bundle's integrity field. Empty exports create
no file and report `created: false` with a null portable digest. Export failures return a nonzero
exit code and an `error` message without disclosing record contents or local paths.

Portable bundles include:
- Active review-free decisions (titles, bodies, and decision key/value positions) and project-scoped Error Memory pairs.
- `schema_version` (`1`) and a canonical SHA-256 `integrity` digest. Note: the SHA-256 digest detects accidental corruption or modification, **not** cryptographic authorship or authenticity. Always inspect untrusted bundles before importing.

Import safeguards:
- Re-runs secret filtering on every incoming decision and error record.
- Rejects symlinks, oversized bundles (> 8 MiB), malformed JSON, unknown schema versions, and checksum mismatches.
- `--dry-run` performs zero SQLite writes and does not create a database file if one does not exist.
- Live import requires explicit confirmation (`--yes` or interactive prompt) and executes inside a single SQLite transaction with full rollback on error.
- Exact duplicates are skipped; competing decision keys, conflicting titles, or conflicting error solutions are reported under `conflicts` and never silently overwritten.
- Imported records bind strictly to the active target project scope, preserving cross-project and independent-clone isolation.
