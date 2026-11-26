"""Vector store wrapper for Chroma (persisted in ./data/chroma, no server required).

Gracefully falls back to a self-contained local SQLite vector store if chromadb is not installed.
"""
import json
import math
import os
import sqlite3
from pathlib import Path
from typing import Any

from lms.config import settings


class SQLiteVectorStore:
    """Self-contained local vector store with a Chroma-compatible API."""

    def __init__(self, folder_path: str):
        self.folder_path = folder_path
        os.makedirs(folder_path, exist_ok=True)
        self.db_path = os.path.join(folder_path, "local_vectors.db")
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS chunks (
                    id TEXT PRIMARY KEY,
                    document TEXT,
                    metadata_json TEXT,
                    embedding_json TEXT
                )
            """)
            conn.commit()

    def add(self, ids: list[str], embeddings: list[list[float]], metadatas: list[dict[str, Any]], documents: list[str]):
        with sqlite3.connect(self.db_path) as conn:
            for chunk_id, emb, meta, doc in zip(ids, embeddings, metadatas, documents):
                conn.execute(
                    "INSERT OR REPLACE INTO chunks (id, document, metadata_json, embedding_json) VALUES (?, ?, ?, ?)",
                    (chunk_id, doc, json.dumps(meta), json.dumps(emb))
                )
            conn.commit()

    def count(self) -> int:
        with sqlite3.connect(self.db_path) as conn:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM chunks")
            return cur.fetchone()[0]

    def delete(self, ids: list[str] | None = None, where: dict | None = None):
        with sqlite3.connect(self.db_path) as conn:
            if ids:
                placeholders = ",".join("?" for _ in ids)
                conn.execute(f"DELETE FROM chunks WHERE id IN ({placeholders})", ids)
            elif where:
                # Basic metadata filter delete
                cur = conn.cursor()
                cur.execute("SELECT id, metadata_json FROM chunks")
                to_delete = []
                for row_id, m_json in cur.fetchall():
                    m = json.loads(m_json)
                    match = True
                    for k, v in where.items():
                        if m.get(k) != v:
                            match = False
                            break
                    if match:
                        to_delete.append(row_id)
                if to_delete:
                    pl = ",".join("?" for _ in to_delete)
                    conn.execute(f"DELETE FROM chunks WHERE id IN ({pl})", to_delete)
            conn.commit()

    def reset(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM chunks")
            conn.commit()

    def query(self, query_embeddings: list[list[float]], n_results: int = 10, where: dict | None = None) -> dict[str, Any]:
        if not query_embeddings:
            return {"ids": [[]], "documents": [[]], "metadatas": [[]], "distances": [[]]}

        q_vec = query_embeddings[0]
        q_norm = math.sqrt(sum(x * x for x in q_vec)) or 1.0

        with sqlite3.connect(self.db_path) as conn:
            cur = conn.cursor()
            cur.execute("SELECT id, document, metadata_json, embedding_json FROM chunks")
            scored = []
            for row_id, doc, meta_json, emb_json in cur.fetchall():
                meta = json.loads(meta_json)
                if where:
                    skip = False
                    for k, v in where.items():
                        # Handle Chroma $in or simple equality
                        if isinstance(v, dict) and "$in" in v:
                            if meta.get(k) not in v["$in"]:
                                skip = True
                                break
                        elif meta.get(k) != v:
                            skip = True
                            break
                    if skip:
                        continue

                emb = json.loads(emb_json)
                dot = sum(a * b for a, b in zip(q_vec, emb))
                e_norm = math.sqrt(sum(x * x for x in emb)) or 1.0
                cosine_sim = dot / (q_norm * e_norm)
                # Chroma cosine distance = 1 - cosine_similarity
                distance = max(0.0, 1.0 - cosine_sim)
                scored.append((distance, row_id, doc, meta))

        # Sort by lowest distance (highest similarity)
        scored.sort(key=lambda x: x[0])
        top = scored[:n_results]

        return {
            "ids": [[item[1] for item in top]],
            "documents": [[item[2] for item in top]],
            "metadatas": [[item[3] for item in top]],
            "distances": [[item[0] for item in top]],
        }


class VectorStore:
    """Chroma-based vector store client pointing to a local directory."""

    def __init__(self, path: str | None = None, collection_name: str = "library_knowledge"):
        self.path = path or settings.chroma_path
        self.collection_name = collection_name
        self._store = None
        self._is_native_chroma = False

        # Attempt to load native chromadb
        try:
            import chromadb
            from chromadb.config import Settings as ChromaSettings
            client = chromadb.PersistentClient(path=self.path, settings=ChromaSettings(anonymized_telemetry=False))
            self._collection = client.get_or_create_collection(
                name=self.collection_name,
                metadata={"hnsw:space": "cosine"}
            )
            self._is_native_chroma = True
        except Exception:
            self._store = SQLiteVectorStore(self.path)

    def add(self, ids: list[str], embeddings: list[list[float]], metadatas: list[dict[str, Any]], documents: list[str]):
        if self._is_native_chroma:
            self._collection.upsert(
                ids=ids,
                embeddings=embeddings,
                metadatas=metadatas,
                documents=documents,
            )
        else:
            self._store.add(ids, embeddings, metadatas, documents)

    def query(self, query_embeddings: list[list[float]], n_results: int = 10, where: dict | None = None) -> dict[str, Any]:
        if self._is_native_chroma:
            kwargs: dict[str, Any] = {
                "query_embeddings": query_embeddings,
                "n_results": n_results,
            }
            if where:
                kwargs["where"] = where
            return self._collection.query(**kwargs)
        else:
            return self._store.query(query_embeddings, n_results=n_results, where=where)

    def count(self) -> int:
        if self._is_native_chroma:
            return self._collection.count()
        return self._store.count()

    def delete(self, ids: list[str] | None = None, where: dict | None = None):
        if self._is_native_chroma:
            kwargs: dict[str, Any] = {}
            if ids:
                kwargs["ids"] = ids
            if where:
                kwargs["where"] = where
            self._collection.delete(**kwargs)
        else:
            self._store.delete(ids=ids, where=where)

    def reset(self):
        if self._is_native_chroma:
            # Delete all documents
            try:
                all_ids = self._collection.get().get("ids", [])
                if all_ids:
                    self._collection.delete(ids=all_ids)
            except Exception:
                pass
        else:
            self._store.reset()


_shared_store: VectorStore | None = None


def get_store(path: str | None = None) -> VectorStore:
    """Return the shared or newly initialized vector store."""
    global _shared_store
    if path or _shared_store is None:
        store = VectorStore(path=path)
        if not path:
            _shared_store = store
        return store
    return _shared_store
