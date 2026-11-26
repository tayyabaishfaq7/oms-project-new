"""Embeddings providers: local, gemini, and fake for deterministic offline testing."""
import hashlib
import math
import re
from typing import Protocol

import httpx

from lms.config import settings


class EmbeddingsProvider(Protocol):
    """Protocol for vector embeddings generation."""

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Compute embeddings for a batch of texts."""
        ...

    def embed_query(self, query: str) -> list[float]:
        """Compute an embedding for a search query."""
        ...


class FakeEmbeddings:
    """Deterministic hash-based embedding for testing and offline execution.

    Maps word n-grams into a fixed-dimension vector (dim=128) and L2-normalizes it.
    Texts with common words or character n-grams have high cosine similarity.
    """

    def __init__(self, dim: int = 128):
        self.dim = dim

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        tokens = re.findall(r"\w+", text.lower())
        if not tokens:
            vec[0] = 1.0
            return vec

        for token in tokens:
            # Word feature
            h = int(hashlib.md5(token.encode("utf-8")).hexdigest(), 16)
            idx = h % self.dim
            vec[idx] += 1.0
            # Character bigram features for sub-word matching
            for i in range(len(token) - 1):
                bi = token[i:i+2]
                h_bi = int(hashlib.md5(bi.encode("utf-8")).hexdigest(), 16)
                vec[h_bi % self.dim] += 0.3

        # L2 normalize
        norm = math.sqrt(sum(x * x for x in vec))
        if norm > 0:
            vec = [x / norm for x in vec]
        else:
            vec[0] = 1.0
        return vec

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]

    def embed_query(self, query: str) -> list[float]:
        return self._embed_one(query)


class GeminiEmbeddings:
    """Google Gemini text-embedding client."""

    def __init__(self, api_key: str | None = None, model: str | None = None):
        self.api_key = api_key or settings.gemini_api_key
        self.model = model or settings.gemini_embedding_model

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:batchEmbedContents?key={self.api_key}"
        requests_payload = [
            {"model": f"models/{self.model}", "content": {"parts": [{"text": t}]}}
            for t in texts
        ]
        resp = httpx.post(url, json={"requests": requests_payload}, timeout=30.0)
        resp.raise_for_status()
        data = resp.json()
        embeddings = data.get("embeddings", [])
        return [e.get("values", []) for e in embeddings]

    def embed_query(self, query: str) -> list[float]:
        res = self.embed_texts([query])
        return res[0] if res else []


class LocalEmbeddings:
    """Local embedding using sentence-transformers or falling back to deterministic vectors."""

    def __init__(self, model_name: str | None = None):
        self.model_name = model_name or settings.embedding_model
        self._model = None
        self._fallback = FakeEmbeddings()
        try:
            from sentence_transformers import SentenceTransformer
            self._model = SentenceTransformer(self.model_name)
        except Exception:
            self._model = None

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if self._model is not None:
            embeddings = self._model.encode(texts, normalize_embeddings=True)
            return [e.tolist() for e in embeddings]
        return self._fallback.embed_texts(texts)

    def embed_query(self, query: str) -> list[float]:
        return self.embed_texts([query])[0]


def get_embeddings(provider: str | None = None) -> EmbeddingsProvider:
    """Return configured embeddings provider."""
    prov = (provider or settings.embedding_provider).lower().strip()
    if prov == "fake":
        return FakeEmbeddings()
    elif prov == "gemini":
        return GeminiEmbeddings()
    elif prov == "local":
        return LocalEmbeddings()
    else:
        return FakeEmbeddings()
