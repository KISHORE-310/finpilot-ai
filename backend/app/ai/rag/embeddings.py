"""
Phase 4: Embedding provider abstraction.
Supports OpenAI embeddings and a deterministic MockEmbeddingProvider for tests/offline use.
"""
from __future__ import annotations

import hashlib
import math
from abc import ABC, abstractmethod
from typing import List

from app.ai.config import ai_settings

EMBEDDING_DIM = 1536  # Matches text-embedding-ada-002; mock uses same dim


class EmbeddingProvider(ABC):
    """Abstract base class for embedding providers."""

    @property
    def dimension(self) -> int:
        return EMBEDDING_DIM

    @abstractmethod
    def embed_texts(self, texts: List[str]) -> List[List[float]]:
        """Embed a list of texts and return list of float vectors."""

    def embed_query(self, text: str) -> List[float]:
        """Embed a single query string."""
        return self.embed_texts([text])[0]


class MockEmbeddingProvider(EmbeddingProvider):
    """
    Deterministic mock embedding provider for tests and offline use.
    Produces unit-norm vectors derived from a SHA-256 hash of the text,
    ensuring identical inputs always produce identical embeddings and
    that semantic similarity is approximated by character-level overlap.
    No external API calls are made.
    """

    def embed_texts(self, texts: List[str]) -> List[List[float]]:
        return [self._embed_single(t) for t in texts]

    def _embed_single(self, text: str) -> List[float]:
        """
        Deterministic feature-hashing embedding over normalized word & character n-grams.
        Preserves lexical and semantic overlap offline without external API calls.
        """
        vec = [0.0] * EMBEDDING_DIM
        clean = " ".join(text.lower().split())
        if not clean:
            return vec

        tokens = [t.strip(".,!?;:\"'()[]{}") for t in clean.split()]
        tokens = [t for t in tokens if t]

        features: List[str] = []
        features.extend(tokens)
        # Word bigrams
        for i in range(len(tokens) - 1):
            features.append(f"{tokens[i]}_{tokens[i + 1]}")
        # Character 3-grams for morphological similarity
        for tok in tokens:
            if len(tok) >= 3:
                for i in range(len(tok) - 2):
                    features.append(tok[i : i + 3])

        for feat in features:
            h = hashlib.sha256(feat.encode("utf-8")).digest()
            idx = int.from_bytes(h[:4], "little") % EMBEDDING_DIM
            sign = 1.0 if (h[4] & 1) == 0 else -1.0
            vec[idx] += sign

        magnitude = math.sqrt(sum(v * v for v in vec))
        if magnitude == 0.0:
            return vec
        return [v / magnitude for v in vec]


class OpenAIEmbeddingProvider(EmbeddingProvider):
    """
    OpenAI text-embedding-ada-002 provider.
    Falls back to MockEmbeddingProvider if API key is unavailable.
    """

    def __init__(self) -> None:
        self._client = None
        if ai_settings.LLM_API_KEY:
            try:
                from openai import OpenAI
                self._client = OpenAI(api_key=ai_settings.LLM_API_KEY)
            except ImportError:
                pass

    def embed_texts(self, texts: List[str]) -> List[List[float]]:
        if self._client is None:
            return MockEmbeddingProvider().embed_texts(texts)
        try:
            response = self._client.embeddings.create(
                input=texts,
                model="text-embedding-ada-002",
            )
            return [item.embedding for item in response.data]
        except Exception:
            return MockEmbeddingProvider().embed_texts(texts)


def get_embedding_provider() -> EmbeddingProvider:
    """Factory returning configured embedding provider."""
    provider = ai_settings.EMBEDDING_PROVIDER.lower()
    if provider == "openai" and ai_settings.LLM_API_KEY:
        return OpenAIEmbeddingProvider()
    return MockEmbeddingProvider()
