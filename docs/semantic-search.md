# Local semantic and hybrid search

Install the optional CPU runtime and download the pinned multilingual E5 model once. Setup downloads about 135 MB of public model and tokenizer files and verifies their SHA-256 checksums. It takes no API key and does not access the memory database.

```powershell
uv sync --extra semantic
uv run --extra semantic agentmemory semantic-setup
```

After setup, run a query offline.

```powershell
uv run --offline --extra semantic agentmemory search --semantic --query "How can I pick up where I left off?" --limit 5
```

Search embeds the query and the current decision texts on the CPU. It compares their normalized vectors by cosine similarity. The existing FTS5 search remains the default. Both modes apply the selected project and archive state. Git evidence and decision conflict checks still determine which content can be shown. Add `--archived` to search archived decisions from the CLI.

## Hybrid search

Use `--hybrid` to combine FTS5 keyword matches with semantic matches.

```powershell
uv run --offline --extra semantic agentmemory search --hybrid --query "SQLITE_BUSY" --limit 5
```

Hybrid search uses Reciprocal Rank Fusion. Each candidate earns a contribution of `1 / (60 + rank)` from each ranking that returns it. The two contributions are added for decisions found by both searches, and ties favor the FTS5 rank and then the decision ID. Each ranker has a candidate window of four times the requested limit, bounded between 20 and 100. When no FTS5 matches exist, eligible semantic candidates supply the results. [Reciprocal Rank Fusion paper](https://cormack.uwaterloo.ca/cormack/cormacksigir09-rrf.pdf)

Hybrid mode uses the same local model files as semantic search. Its FTS5 component uses the first 32 words of the query and is skipped if there are no words. The CLI can build a missing FTS5 index for older databases on first use. For MCP hybrid search on an older database, first run `agentmemory search` against that database to build the index.

## When no candidate qualifies

Semantic candidates need a cosine similarity of at least `0.792` and must be within `0.035` of the best semantic score for that query. Both checks apply before hybrid rank fusion. Hybrid mode also retains its FTS5 keyword matches. A standalone underscore-delimited identifier such as `SQLITE_BUSY` must appear as a whole identifier in the selected project's current search scope before either mode looks for semantic neighbors.

When neither ranking has a qualifying candidate, the CLI prints `No matching decisions.` and MCP returns an empty `decisions` list. Relevant records that require review still produce review metadata. The score thresholds are specific to the pinned local model and may suppress weak paraphrases. [Multilingual E5 score distribution](https://huggingface.co/intfloat/multilingual-e5-small#faq)

## Explaining search ranking

Pass `--explain` (optionally with `--json`) to inspect why each returned decision matched and ranked where it did:

```sh
agentmemory search --query "SQLITE_BUSY" --explain
agentmemory search --query "SQLITE_BUSY" --explain --json
agentmemory search --hybrid --query "SQLITE_BUSY" --explain --json
```

Default `search` output and MCP `memory_search` responses are unchanged when `--explain` is omitted. With `--explain --json`, each entry in `results` includes a deterministic `explain` breakdown from the existing ranking pass:

- `fts5_rank` and `fts5_bm25` for FTS5 lexical matches (`--query` default and `--hybrid`).
- `checkpoint_boost`, `checkpoint_score`, and `checkpoint_count` for recent session handoff references (active decisions only).
- `semantic_rank` and `semantic_score` (cosine similarity) when `--semantic` or `--hybrid` is enabled.
- `rrf` (`k`, `rank`, `score`, `lexical_rank`, `lexical_score`, `semantic_rank`, `semantic_score`) in `--hybrid` mode.
- `review_gate`, `active_filters`, `evidence_review_count`, and `conflict_detected`, alongside count-only `summary.withheld_by_reason` at the top level.

Explanation metadata never echoes the search query, raw evidence paths, conflicting peer IDs, or withheld decision text.

## MCP

For MCP, install the optional dependencies in the local environment that launches `agentmemory-mcp`. The configured Git worktree still determines the project. Use the existing `memory_search` tool with this request.

```json
{"request":{"query":"How can I pick up where I left off?","mode":"semantic","limit":5}}
```

Use `"mode":"hybrid"` in the request to combine both rankings.

The model lives under the standard local AgentMemory data directory. Set `AGENTMEMORY_MODEL_DIR` in the CLI or MCP server environment to use another location. SQLite backups contain the source decisions and any saved vectors. Run model setup separately on a new installation.

## SQLite vector cache

Semantic and hybrid searches cache decision vectors on first use. Later searches reuse vectors for unchanged decision text and the same model version. Queries are embedded as needed and are never saved to the cache.

Changing a title or body removes the corresponding cached vector in the same SQLite transaction. The next search computes the new vector. Archiving keeps the vector available for archived search. Permanent deletion removes the vector along with the decision. Searches can still use in-memory vectors when the database is read-only or another writer temporarily prevents a cache write.

Both modes scan the selected project's vectors, so ranking time still grows with project size. The model uses up to 512 tokens per input. Local inference uses up to three ONNX Runtime threads to speed up filling an empty vector cache.

The optional integration tests exercise the real model in English and Turkish and through MCP stdio. Run them after setup.

```powershell
$env:AGENTMEMORY_TEST_SEMANTIC = "1"
uv run --offline --extra semantic pytest -q
```

[Multilingual E5 model card](https://huggingface.co/intfloat/multilingual-e5-small) · [Pinned quantized ONNX export](https://huggingface.co/Xenova/multilingual-e5-small/tree/761b726dd34fb83930e26aab4e9ac3899aa1fa78) · [ONNX Runtime CPU inference](https://onnxruntime.ai/docs/api/python/api_summary.html#load-and-run-a-model)
