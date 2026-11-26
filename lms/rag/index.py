"""Knowledge base indexing pipeline: chunks KnowledgeDocument rows and stores them in Chroma."""
import hashlib
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from lms.core.audit import audit
from lms.core.time import now_utc
from lms.models.knowledge import KnowledgeDocument
from lms.rag.chunker import chunk_document
from lms.rag.embeddings import get_embeddings
from lms.rag.store import get_store


def index_knowledge_documents(db: Session, force: bool = False, library_id: int | None = None, user_id: int | None = None) -> dict:
    """Index knowledge documents from the database into the vector store."""
    stmt = select(KnowledgeDocument)
    if library_id is not None:
        stmt = stmt.where((KnowledgeDocument.library_id == library_id) | (KnowledgeDocument.library_id.is_(None)))

    docs = db.scalars(stmt).all()
    store = get_store()
    embeddings_provider = get_embeddings()

    indexed_count = 0
    total_chunks = 0

    batch_ids: list[str] = []
    batch_texts: list[str] = []
    batch_metas: list[dict] = []

    for doc in docs:
        current_hash = hashlib.sha256(doc.content.encode("utf-8")).hexdigest()
        needs_index = force or doc.indexed_at is None or doc.content_hash != current_hash

        if not needs_index:
            continue

        chunks = chunk_document(doc)
        if not chunks:
            continue

        for chunk in chunks:
            batch_ids.append(chunk.chunk_id)
            batch_texts.append(chunk.content)
            batch_metas.append({
                "doc_id": chunk.doc_id,
                "book_id": chunk.book_id if chunk.book_id is not None else -1,
                "author_id": chunk.author_id if chunk.author_id is not None else -1,
                "library_id": chunk.library_id if chunk.library_id is not None else -1,
                "doc_type": chunk.doc_type,
                "title": chunk.title,
                "language": chunk.language,
                "chunk_index": chunk.chunk_index,
            })

        doc.content_hash = current_hash
        doc.indexed_at = now_utc()
        indexed_count += 1
        total_chunks += len(chunks)

        # Batch write in groups of 100 chunks
        if len(batch_texts) >= 100:
            embs = embeddings_provider.embed_texts(batch_texts)
            store.add(ids=batch_ids, embeddings=embs, metadatas=batch_metas, documents=batch_texts)
            batch_ids, batch_texts, batch_metas = [], [], []

    # Final batch
    if batch_texts:
        embs = embeddings_provider.embed_texts(batch_texts)
        store.add(ids=batch_ids, embeddings=embs, metadatas=batch_metas, documents=batch_texts)

    db.commit()

    audit(
        db,
        library_id=library_id,
        user_id=user_id,
        action="knowledge.index",
        entity="knowledge_documents",
        entity_id=None,
        detail=f"Indexed {indexed_count} documents ({total_chunks} chunks)",
    )

    return {
        "indexed_documents": indexed_count,
        "total_chunks": total_chunks,
        "store_count": store.count(),
    }


if __name__ == "__main__":
    from lms.db import SessionLocal
    with SessionLocal() as session:
        res = index_knowledge_documents(session, force=True)
        print("Indexing completed:", res)
