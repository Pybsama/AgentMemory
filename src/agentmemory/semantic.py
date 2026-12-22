import hashlib
import heapq
import math
import re
import sqlite3
import struct
from contextlib import closing
from itertools import batched
from pathlib import Path

from .database.embeddings import CachedEmbedding, read_embeddings, save_embeddings
from .embedding_model import MODEL_REVISION, _load_encoder, model_directory
from .priority import priorities, prioritize, priority_boost, priority_signals
from .storage import (
    SearchDocument,
    SearchMatch,
    decision_search_match,
    get_decision,
    list_search_documents,
    search_decisions,
)

MAX_DOCUMENT_CHARACTERS = 8192
BATCH_SIZE = 16
RRF_RANK_CONSTANT = 60
MIN_SEMANTIC_SIMILARITY = 0.792
SEMANTIC_TOP_SCORE_MARGIN = 0.035
_IDENTIFIER = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)+", re.IGNORECASE | re.ASCII)
# Bump the format version when passage preparation or vector encoding changes.
EMBEDDING_MODEL_KEY = f"multilingual-e5-small:{MODEL_REVISION}:v1:{MAX_DOCUMENT_CHARACTERS}"


def uses_identifier_anchor(query: str) -> bool:
    return _IDENTIFIER.fullmatch(query.strip()) is not None


def _rank_semantic(
    documents: list[SearchDocument], query: str, limit: int, cached: dict[int, CachedEmbedding],
) -> tuple[
    list[SearchDocument],
    list[tuple[int, str, str, CachedEmbedding]],
    dict[int, tuple[int, float]],
]:
    encoder = _load_encoder(model_directory())
    query_vector = tuple(map(float, encoder.encode([f"query: {query}"])[0]))
    vector_format = struct.Struct(f"<{len(query_vector)}f")
    fresh: list[tuple[int, str, str, CachedEmbedding]] = []

    def similarity(packed: bytes) -> float:
        return math.sumprod(vector_format.unpack(packed), query_vector)

    def scored_documents():
        for batch in batched(documents, BATCH_SIZE):
            misses = []
            for document in batch:
                decision_id, title, body = document
                passage = f"passage: {title}\n{body}"[:MAX_DOCUMENT_CHARACTERS]
                fingerprint = hashlib.sha256(passage.encode("utf-8")).digest()
                entry = cached.get(decision_id)
                if (
                    entry is not None
                    and entry.fingerprint == fingerprint
                    and isinstance(entry.vector, bytes)
                    and len(entry.vector) == vector_format.size
                ):
                    score = similarity(entry.vector)
                    if math.isfinite(score):
                        yield score, document
                        continue
                misses.append((document, passage, fingerprint))

            if misses:
                vectors = encoder.encode([passage for _, passage, _ in misses])
                for (document, _, fingerprint), vector in zip(misses, vectors, strict=True):
                    packed = vector_format.pack(*vector)
                    # Rank new vectors at the same precision as cache hits.
                    score = similarity(packed)
                    if not math.isfinite(score):
                        continue
                    fresh.append((*document, CachedEmbedding(fingerprint, packed)))
                    yield score, document

    ranked = heapq.nlargest(limit, scored_documents(), key=lambda item: (item[0], -item[1][0]))
    if not ranked:
        return [], fresh, {}
    minimum = max(MIN_SEMANTIC_SIMILARITY, ranked[0][0] - SEMANTIC_TOP_SCORE_MARGIN)
    kept = [(score, document) for score, document in ranked if score >= minimum]
    semantic_scores = {
        document[0]: (rank, score)
        for rank, (score, document) in enumerate(kept, start=1)
    }
    return [document for _, document in kept], fresh, semantic_scores


def _matches_identifier(pattern: re.Pattern[str], title: str, body: str) -> bool:
    return pattern.search(title) is not None or pattern.search(body) is not None


def _fuse_rankings(
    lexical: list[SearchDocument], semantic: list[SearchDocument],
) -> tuple[list[SearchDocument], dict[int, dict[str, int | float | None]]]:
    """Fuse the ranks with equal weights and keep one result per decision ID."""
    documents = {}
    scores: dict[int, float] = {}
    lexical_ranks = {document[0]: rank for rank, document in enumerate(lexical, start=1)}
    semantic_ranks = {document[0]: rank for rank, document in enumerate(semantic, start=1)}
    for ranking in (lexical, semantic):
        for rank, document in enumerate(ranking, start=1):
            decision_id = document[0]
            documents[decision_id] = document
            scores[decision_id] = scores.get(decision_id, 0.0) + 1 / (RRF_RANK_CONSTANT + rank)

    ordered_ids = sorted(
        scores, key=lambda decision_id: (-scores[decision_id], lexical_ranks.get(decision_id, math.inf), decision_id)
    )
    rrf_details: dict[int, dict[str, int | float | None]] = {}
    for fused_rank, decision_id in enumerate(ordered_ids, start=1):
        lex_rank = lexical_ranks.get(decision_id)
        sem_rank = semantic_ranks.get(decision_id)
        lex_score = round(1 / (RRF_RANK_CONSTANT + lex_rank), 6) if lex_rank is not None else 0.0
        sem_score = round(1 / (RRF_RANK_CONSTANT + sem_rank), 6) if sem_rank is not None else 0.0
        rrf_details[decision_id] = {
            "k": RRF_RANK_CONSTANT,
            "rank": fused_rank,
            "score": round(scores[decision_id], 6),
            "lexical_rank": lex_rank,
            "lexical_score": lex_score,
            "semantic_rank": sem_rank,
            "semantic_score": sem_score,
        }
    return [documents[decision_id] for decision_id in ordered_ids], rrf_details


def semantic_search(
    database: Path, project_id: str, query: str, limit: int, *,
    archived: bool = False, hybrid: bool = False,
    explanations: dict[int, dict[str, object]] | None = None,
) -> list[SearchMatch]:
    query = query.strip()
    if not query or len(query) > 512:
        raise ValueError("Semantic search requires 1–512 query characters.")
    if not 1 <= limit <= 100:
        raise ValueError("Search limit must be between 1 and 100.")

    candidate_limit = min(100, max(20, 4 * limit)) if hybrid else limit + 3
    lexical: list[SearchDocument] = []
    lexical_signals: dict[int, dict[str, object]] = {}
    identifier = None
    if _IDENTIFIER.fullmatch(query):
        identifier = re.compile(rf"(?<!\w){re.escape(query)}(?!\w)", re.IGNORECASE)

    database = database.resolve()
    db_uri = f"{database.as_uri()}?mode=ro"
    with closing(sqlite3.connect(db_uri, uri=True)) as connection:
        connection.execute("BEGIN")
        documents = list_search_documents(connection, project_id, archived=archived)
        if not documents:
            return []
        if identifier and not any(_matches_identifier(identifier, title, body) for _, title, body in documents):
            return []
        cached = read_embeddings(connection, project_id, EMBEDDING_MODEL_KEY)
        if hybrid:
            lexical = [
                (int(row["id"]), str(row["title"]), str(row["body"]))
                for row in search_decisions(
                    connection, project_id=project_id, query=query, limit=candidate_limit,
                    archived=archived, strict_query=False,
                    explanations=lexical_signals if explanations is not None else None,
                )
                if identifier is None or _matches_identifier(identifier, str(row["title"]), str(row["body"]))
            ]

    ranked, fresh, semantic_scores = _rank_semantic(documents, query, candidate_limit, cached)
    save_embeddings(database, project_id, EMBEDDING_MODEL_KEY, fresh)
    rrf_details: dict[int, dict[str, int | float | None]] = {}
    if hybrid:
        ranked, rrf_details = _fuse_rankings(lexical, ranked)
    matches = []
    with closing(sqlite3.connect(db_uri, uri=True)) as connection:
        connection.execute("BEGIN")
        scores = None
        counts = None
        if not archived:
            if explanations is not None:
                scores, counts = priority_signals(connection, project_id)
            else:
                scores = priorities(connection, project_id)
            ranked = prioritize(ranked, scores, lambda row: row[0])
        for decision_id, title, body in ranked:
            current = get_decision(connection, project_id, decision_id, archived=archived)
            if current is not None and (current["title"], current["body"]) == (title, body):
                matches.append(decision_search_match(connection, project_id, current, archived=archived))
                if explanations is not None:
                    score = scores[decision_id] if scores is not None else 0
                    count = counts[decision_id] if counts is not None else 0
                    sem_entry = semantic_scores.get(decision_id)
                    info: dict[str, object] = {"rank": len(matches)}
                    if hybrid:
                        rrf = rrf_details[decision_id]
                        lex_entry = lexical_signals.get(decision_id) if rrf["lexical_rank"] is not None else None
                        info["fts5_rank"] = rrf["lexical_rank"]
                        info["fts5_bm25"] = lex_entry["fts5_bm25"] if lex_entry is not None else None
                        info["semantic_rank"] = rrf["semantic_rank"]
                        info["semantic_score"] = (
                            round(float(sem_entry[1]), 6) + 0.0 if sem_entry is not None else None
                        )
                        info["rrf"] = rrf
                    else:
                        info["semantic_rank"] = sem_entry[0] if sem_entry is not None else None
                        info["semantic_score"] = (
                            round(float(sem_entry[1]), 6) + 0.0 if sem_entry is not None else None
                        )
                    info["checkpoint_boost"] = round(priority_boost(score), 4) + 0.0
                    info["checkpoint_score"] = score
                    info["checkpoint_count"] = count
                    explanations[decision_id] = info
                if len(matches) == limit:
                    break
    return matches
