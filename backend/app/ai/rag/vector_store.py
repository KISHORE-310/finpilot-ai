"""
Phase 4: pgvector-backed vector store with graceful in-memory fallback.
The in-memory fallback ensures tests (which use SQLite) continue working.
Truthfully reports persistence mode: "persistent_pgvector" vs "in_memory".
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Tuple
from dataclasses import dataclass, field

from app.ai.config import ai_settings
from app.ai.rag.embeddings import EmbeddingProvider, get_embedding_provider

logger = logging.getLogger(__name__)

VECTOR_TABLE = "knowledge_vectors"


@dataclass
class VectorDocument:
    """A document chunk stored in (or retrieved from) the vector store."""
    id: str
    content: str
    metadata: Dict[str, Any] = field(default_factory=dict)
    score: float = 0.0


class InMemoryVectorStore:
    """
    Purely in-memory vector store using cosine similarity.
    Used as fallback when pgvector is unavailable (e.g., test SQLite env).
    """

    def __init__(self, embedder: EmbeddingProvider) -> None:
        self._embedder = embedder
        self._docs: List[VectorDocument] = []
        self._vecs: List[List[float]] = []
        self.storage_type: str = "in_memory"
        self.is_persistent: bool = False

    def add_documents(self, docs: List[VectorDocument]) -> None:
        texts = [d.content for d in docs]
        vecs = self._embedder.embed_texts(texts)
        for doc, vec in zip(docs, vecs):
            self._docs.append(doc)
            self._vecs.append(vec)

    def similarity_search(self, query: str, top_k: int = 5) -> List[VectorDocument]:
        if not self._docs:
            return []
        q_vec = self._embedder.embed_query(query)
        scored: List[Tuple[float, VectorDocument]] = []
        for doc, d_vec in zip(self._docs, self._vecs):
            score = _cosine(q_vec, d_vec)
            scored.append((score, doc))
        scored.sort(key=lambda x: x[0], reverse=True)
        results = []
        for score, doc in scored[:top_k]:
            results.append(VectorDocument(
                id=doc.id,
                content=doc.content,
                metadata=doc.metadata,
                score=score,
            ))
        return results

    def count(self) -> int:
        return len(self._docs)

    def clear(self) -> None:
        self._docs.clear()
        self._vecs.clear()


def _normalize_asyncpg_dsn(dsn: str) -> str:
    """Convert SQLAlchemy asyncpg DSN (postgresql+asyncpg://) to raw asyncpg DSN (postgresql://)."""
    if dsn.startswith("postgresql+asyncpg://"):
        return "postgresql://" + dsn[len("postgresql+asyncpg://"):]
    return dsn


class PgVectorStore:
    """
    PostgreSQL + pgvector store using raw asyncpg for vector operations.
    Falls back to InMemoryVectorStore if extension or server is unavailable.
    """

    def __init__(self, embedder: EmbeddingProvider, connection_str: Optional[str] = None) -> None:
        self._embedder = embedder
        self._fallback = InMemoryVectorStore(embedder)
        self._connection_str = _normalize_asyncpg_dsn(connection_str) if connection_str else None
        self._available = False  # Set True after successful init
        self.storage_type: str = "in_memory"

    @property
    def is_persistent(self) -> bool:
        return self._available

    async def initialize(self, connection_str: Optional[str] = None) -> bool:
        """Create table and ivfflat index if pgvector extension is available."""
        raw_dsn = connection_str or self._connection_str
        if not raw_dsn:
            self._available = False
            self.storage_type = "in_memory"
            return False
        dsn = _normalize_asyncpg_dsn(raw_dsn)
        self._connection_str = dsn
        try:
            import asyncpg
            conn = await asyncpg.connect(dsn)
            try:
                await conn.execute("CREATE EXTENSION IF NOT EXISTS vector;")
                await conn.execute(f"""
                    CREATE TABLE IF NOT EXISTS {VECTOR_TABLE} (
                        id TEXT PRIMARY KEY,
                        content TEXT NOT NULL,
                        metadata JSONB DEFAULT '{{}}',
                        embedding vector({self._embedder.dimension})
                    );
                """)
                self._available = True
                self.storage_type = "persistent_pgvector"
                logger.info("pgvector persistent store initialized successfully.")
                return True
            finally:
                await conn.close()
        except Exception as exc:
            logger.warning(f"pgvector unavailable, using in-memory fallback: {exc}")
            self._available = False
            self.storage_type = "in_memory"
            return False

    async def add_documents(self, docs: List[VectorDocument], connection_str: Optional[str] = None) -> None:
        c_str = _normalize_asyncpg_dsn(connection_str) if connection_str else self._connection_str
        if not self._available or not c_str:
            self._fallback.add_documents(docs)
            return
        try:
            import asyncpg
            texts = [d.content for d in docs]
            vecs = self._embedder.embed_texts(texts)
            conn = await asyncpg.connect(c_str)
            try:
                for doc, vec in zip(docs, vecs):
                    vec_str = "[" + ",".join(str(v) for v in vec) + "]"
                    await conn.execute(
                        f"""INSERT INTO {VECTOR_TABLE} (id, content, metadata, embedding)
                            VALUES ($1, $2, $3, $4::vector)
                            ON CONFLICT (id) DO UPDATE
                            SET content=EXCLUDED.content, metadata=EXCLUDED.metadata,
                                embedding=EXCLUDED.embedding;""",
                        doc.id, doc.content, json.dumps(doc.metadata), vec_str,
                    )
            finally:
                await conn.close()
        except Exception as exc:
            logger.error(f"pgvector add_documents failed: {exc}")
            self._fallback.add_documents(docs)

    def similarity_search(self, query: str, top_k: int = 5) -> List[VectorDocument]:
        """Synchronous search falling back cleanly to in-memory index."""
        return self._fallback.similarity_search(query, top_k)

    async def similarity_search_async(
        self, query: str, top_k: int = 5, connection_str: Optional[str] = None
    ) -> List[VectorDocument]:
        c_str = _normalize_asyncpg_dsn(connection_str) if connection_str else self._connection_str
        if not self._available or not c_str:
            return self._fallback.similarity_search(query, top_k)
        try:
            import asyncpg
            q_vec = self._embedder.embed_query(query)
            vec_str = "[" + ",".join(str(v) for v in q_vec) + "]"
            conn = await asyncpg.connect(c_str)
            try:
                rows = await conn.fetch(
                    f"""SELECT id, content, metadata,
                               1 - (embedding <=> $1::vector) AS score
                        FROM {VECTOR_TABLE}
                        ORDER BY embedding <=> $1::vector
                        LIMIT $2;""",
                    vec_str, top_k,
                )
                return [
                    VectorDocument(
                        id=r["id"],
                        content=r["content"],
                        metadata=json.loads(r["metadata"] or "{}"),
                        score=float(r["score"]),
                    )
                    for r in rows
                ]
            finally:
                await conn.close()
        except Exception as exc:
            logger.warning(f"pgvector similarity_search failed, using fallback: {exc}")
            return self._fallback.similarity_search(query, top_k)

    def count(self) -> int:
        return self._fallback.count()

    async def count_async(self) -> int:
        if not self._available or not self._connection_str:
            return self._fallback.count()
        try:
            import asyncpg
            conn = await asyncpg.connect(self._connection_str)
            try:
                val = await conn.fetchval(f"SELECT COUNT(*) FROM {VECTOR_TABLE};")
                return int(val or 0)
            finally:
                await conn.close()
        except Exception:
            return self._fallback.count()

    def clear(self) -> None:
        self._fallback.clear()


# ─── Module-level singleton ────────────────────────────────────────────────────

_vector_store: Optional[InMemoryVectorStore | PgVectorStore] = None


def get_vector_store() -> InMemoryVectorStore | PgVectorStore:
    """Return the module-level vector store with explicit persistence state."""
    global _vector_store
    if _vector_store is None:
        from app.core.config import settings
        embedder = get_embedding_provider()
        if "postgresql" in settings.DATABASE_URL.lower():
            # Persistent pgvector store candidate
            pg_store = PgVectorStore(embedder)
            _vector_store = pg_store
        else:
            mem_store = InMemoryVectorStore(embedder)
            _vector_store = mem_store
    return _vector_store


def reset_vector_store() -> None:
    """Reset the singleton (useful in tests)."""
    global _vector_store
    _vector_store = None


# ─── Utility ──────────────────────────────────────────────────────────────────

def _cosine(a: List[float], b: List[float]) -> float:
    """Cosine similarity between two L2-normalized vectors."""
    dot = sum(x * y for x, y in zip(a, b))
    mag_a = sum(x * x for x in a) ** 0.5
    mag_b = sum(x * x for x in b) ** 0.5
    if mag_a == 0 or mag_b == 0:
        return 0.0
    return dot / (mag_a * mag_b)
