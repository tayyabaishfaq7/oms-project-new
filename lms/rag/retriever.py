"""Retriever module: semantic search over library knowledge chunks."""
from dataclasses import dataclass
from typing import Any

from lms.config import settings
from lms.rag.embeddings import get_embeddings
from lms.rag.store import get_store


@dataclass
class SearchResult:
    """A scored result from the knowledge base."""
    chunk_id: str
    doc_id: int
    book_id: int | None
    author_id: int | None
    library_id: int | None
    doc_type: str
    title: str
    language: str
    content: str
    score: float


def retrieve(
    query: str,
    library_id: int | None = None,
    doc_types: list[str] | None = None,
    top_k: int | None = None,
    min_score: float | None = None,
) -> list[SearchResult]:
    """Search library knowledge base for relevant chunks.

    Tenant scoping rule: A user can see documents with their library_id OR library_id is None (shared docs).
    Superadmin (library_id is None) can see all documents.
    """
    top_k = top_k or settings.rag_top_k
    min_score = min_score if min_score is not None else settings.rag_min_score
    candidates = max(settings.rag_candidates, top_k)

    embeddings = get_embeddings()
    q_vec = embeddings.embed_query(query)

    store = get_store()
    raw = store.query(query_embeddings=[q_vec], n_results=candidates)

    ids = raw.get("ids", [[]])[0]
    docs = raw.get("documents", [[]])[0]
    metas = raw.get("metadatas", [[]])[0]
    distances = raw.get("distances", [[]])[0]

    results: list[SearchResult] = []
    for chunk_id, doc_text, meta, dist in zip(ids, docs, metas, distances):
        # Cosine distance to similarity: similarity = 1 - distance
        similarity = max(0.0, 1.0 - dist)

        # Scoping check:
        # If library_id is set for caller, allow chunks matching this library_id OR shared (library_id is None)
        chunk_lib = meta.get("library_id")
        if chunk_lib == -1:
            chunk_lib = None
        if library_id is not None:
            if chunk_lib is not None and chunk_lib != library_id:
                continue

        # Doc type filter
        chunk_type = meta.get("doc_type")
        if doc_types and chunk_type not in doc_types:
            continue

        results.append(
            SearchResult(
                chunk_id=chunk_id,
                doc_id=meta.get("doc_id", 0),
                book_id=None if meta.get("book_id") == -1 else meta.get("book_id"),
                author_id=None if meta.get("author_id") == -1 else meta.get("author_id"),
                library_id=chunk_lib,
                doc_type=chunk_type or "document",
                title=meta.get("title", "Untitled"),
                language=meta.get("language", "en"),
                content=doc_text,
                score=round(similarity, 4),
            )
        )

    # Sort descending by score
    results.sort(key=lambda r: r.score, reverse=True)

    # Apply min_score filter if we have enough matches, otherwise keep top results
    filtered = [r for r in results if r.score >= min_score]
    if not filtered and results:
        # If none met strict threshold, return top matches so user gets relevant context
        filtered = results[:top_k]
    else:
        filtered = filtered[:top_k]

    return filtered
