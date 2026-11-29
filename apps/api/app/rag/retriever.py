"""Hybrid retrieval: pgvector cosine search + Postgres full-text search, fused with RRF.

- Vector search captures paraphrases ("money back" ≈ "refund").
- Full-text search catches exact tokens embeddings blur ("SYNC-507", "2FA", "SAML").
- Reciprocal Rank Fusion (k=60) merges the two rank lists without score calibration.
- Tier filter is a hard SQL predicate: a Free user can never be grounded on Pro-only text.
- We always return the true cosine similarity per chunk (even keyword-only hits), because
  the confidence guardrail thresholds on similarity, not on the fused rank score.
"""

from __future__ import annotations

import asyncpg
import numpy as np

from app.rag.embeddings import Embedder
from app.rag.models import DocType, RetrievedChunk, Tier

RRF_K = 60

_HYBRID_SQL = """
WITH vec AS (
    SELECT id, row_number() OVER (ORDER BY embedding <=> $1) AS rnk
    FROM kb_chunks
    WHERE ($3::text[] IS NULL OR tiers && $3::text[])
      AND ($4::text IS NULL OR doc_type = $4::text)
    ORDER BY embedding <=> $1
    LIMIT $5
),
kw AS (
    SELECT id, row_number() OVER (ORDER BY ts_rank_cd(tsv, q) DESC) AS rnk
    FROM kb_chunks, websearch_to_tsquery('english', $2) AS q
    WHERE tsv @@ q
      AND ($3::text[] IS NULL OR tiers && $3::text[])
      AND ($4::text IS NULL OR doc_type = $4::text)
    ORDER BY ts_rank_cd(tsv, q) DESC
    LIMIT $5
)
SELECT c.id, c.doc_id, c.doc_title, c.doc_type, c.section_path, c.tiers, c.content,
       1 - (c.embedding <=> $1)                       AS cosine_similarity,
       vec.rnk                                        AS vector_rank,
       kw.rnk                                         AS keyword_rank,
       COALESCE(1.0 / ($7 + vec.rnk), 0) + COALESCE(1.0 / ($7 + kw.rnk), 0) AS rrf_score
FROM kb_chunks c
LEFT JOIN vec ON vec.id = c.id
LEFT JOIN kw  ON kw.id  = c.id
WHERE vec.id IS NOT NULL OR kw.id IS NOT NULL
ORDER BY rrf_score DESC
LIMIT $6
"""


class HybridRetriever:
    def __init__(self, pool: asyncpg.Pool, embedder: Embedder, candidates: int = 20):
        self.pool = pool
        self.embedder = embedder
        self.candidates = candidates

    async def search(
        self,
        query: str,
        tier: Tier | None = None,
        doc_type: DocType | None = None,
        k: int = 5,
    ) -> list[RetrievedChunk]:
        """Search the KB. tier=None (unverified user) searches only 'all'-tier content."""
        [qvec] = await self.embedder.embed([query])
        tiers = [tier, "all"] if tier else ["all"]
        rows = await self.pool.fetch(
            _HYBRID_SQL,
            np.asarray(qvec, dtype=np.float32),
            query,
            tiers,
            doc_type,
            self.candidates,
            k,
            RRF_K,
        )
        return [
            RetrievedChunk(
                id=r["id"],
                doc_id=r["doc_id"],
                doc_title=r["doc_title"],
                doc_type=r["doc_type"],
                section_path=r["section_path"],
                tiers=list(r["tiers"]),
                content=r["content"],
                cosine_similarity=float(r["cosine_similarity"]),
                vector_rank=r["vector_rank"],
                keyword_rank=r["keyword_rank"],
                rrf_score=float(r["rrf_score"]),
            )
            for r in rows
        ]
