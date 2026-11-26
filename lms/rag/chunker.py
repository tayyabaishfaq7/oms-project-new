"""Document chunker for knowledge base indexing."""
from dataclasses import dataclass
import re

from lms.config import settings
from lms.models.knowledge import KnowledgeDocument


@dataclass
class DocChunk:
    """A single indexable chunk of a KnowledgeDocument."""
    chunk_id: str
    doc_id: int
    book_id: int | None
    author_id: int | None
    library_id: int | None
    doc_type: str
    title: str
    language: str
    chunk_index: int
    content: str


def chunk_text(text: str, max_tokens: int | None = None, overlap: int | None = None) -> list[str]:
    """Split text into overlapping chunks respecting paragraph and line boundaries."""
    max_tokens = max_tokens or settings.rag_chunk_tokens
    overlap = overlap or settings.rag_chunk_overlap

    # Approximate words to tokens (~0.75 words per token)
    max_words = max(int(max_tokens * 0.75), 30)
    overlap_words = max(int(overlap * 0.75), 5)

    paragraphs = re.split(r"\n\s*\n", text.strip())
    chunks: list[str] = []
    current_words: list[str] = []

    for para in paragraphs:
        words = para.split()
        if not words:
            continue

        if len(current_words) + len(words) <= max_words:
            current_words.extend(words)
        else:
            if current_words:
                chunks.append(" ".join(current_words))
                current_words = current_words[-overlap_words:] if len(current_words) > overlap_words else []
            
            # If a single paragraph is too large, split it by words
            while len(words) > max_words:
                chunks.append(" ".join(words[:max_words]))
                words = words[max_words - overlap_words:]
            current_words.extend(words)

    if current_words:
        chunks.append(" ".join(current_words))

    return chunks or [text.strip()]


def chunk_document(doc: KnowledgeDocument, max_tokens: int | None = None, overlap: int | None = None) -> list[DocChunk]:
    """Split a KnowledgeDocument into DocChunks with consistent metadata."""
    pieces = chunk_text(doc.content, max_tokens=max_tokens, overlap=overlap)
    chunks = []
    for idx, piece in enumerate(pieces):
        chunk_id = f"doc_{doc.id}_c{idx}"
        chunks.append(
            DocChunk(
                chunk_id=chunk_id,
                doc_id=doc.id,
                book_id=doc.book_id,
                author_id=doc.author_id,
                library_id=doc.library_id,
                doc_type=doc.doc_type,
                title=doc.title,
                language=doc.language,
                chunk_index=idx,
                content=piece,
            )
        )
    return chunks
