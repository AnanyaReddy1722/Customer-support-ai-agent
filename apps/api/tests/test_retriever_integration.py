"""Integration test against a real pgvector Postgres (docker compose up postgres).

Uses the offline HashingEmbedder, so it validates SQL, tier filtering and RRF fusion,
not embedding quality (that's what evals/ is for). Skips if Postgres is unreachable.
"""

import os
from collections.abc import AsyncIterator

import asyncpg
import pytest
import pytest_asyncio
from pgvector.asyncpg import register_vector

from app.core.config import get_settings
from app.db.migrate import apply_migrations
from app.rag.chunker import chunk_directory
from app.rag.embeddings import HashingEmbedder
from app.rag.ingest import ingest
from app.rag.retriever import HybridRetriever

DB_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://support:change-me@127.0.0.1:5440/support_test"
)


async def _init(conn: asyncpg.Connection) -> None:
    await register_vector(conn)


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def retriever() -> AsyncIterator[HybridRetriever]:
    admin_url = DB_URL.rsplit("/", 1)[0] + "/postgres"
    try:
        admin = await asyncpg.connect(admin_url, timeout=10)
    except (OSError, TimeoutError, asyncpg.PostgresError) as exc:
        pytest.skip(f"Postgres not reachable: {exc!r}")
    db = DB_URL.rsplit("/", 1)[1]
    await admin.execute(f'DROP DATABASE IF EXISTS "{db}"')
    await admin.execute(f'CREATE DATABASE "{db}"')
    await admin.close()

    conn = await asyncpg.connect(DB_URL)
    await apply_migrations(conn)
    await conn.close()

    pool = await asyncpg.create_pool(DB_URL, init=_init)
    embedder = HashingEmbedder()
    chunks = chunk_directory(get_settings().policies_dir)
    stats = await ingest(pool, embedder, chunks)
    assert stats["embedded"] == len(chunks)
    # second run is a no-op thanks to content hashes
    stats2 = await ingest(pool, embedder, chunks)
    assert stats2["embedded"] == 0 and stats2["unchanged"] == len(chunks)

    yield HybridRetriever(pool, embedder)
    await pool.close()


@pytest.mark.asyncio(loop_scope="module")
async def test_keyword_hit_for_error_code(retriever: HybridRetriever) -> None:
    results = await retriever.search("what does SYNC-507 mean", tier="free")
    assert results
    assert results[0].doc_id == "troubleshooting-sync"
    assert results[0].keyword_rank is not None


@pytest.mark.asyncio(loop_scope="module")
async def test_tier_filter_is_hard(retriever: HybridRetriever) -> None:
    free = await retriever.search("API rate limit 429 retry-after", tier="free", k=10)
    assert all(r.doc_id != "troubleshooting-api" for r in free)
    pro = await retriever.search("API rate limit 429 retry-after", tier="pro", k=10)
    assert any(r.doc_id == "troubleshooting-api" for r in pro)
    for r in pro:
        assert "pro" in r.tiers or "all" in r.tiers


@pytest.mark.asyncio(loop_scope="module")
async def test_unverified_user_sees_only_shared_content(retriever: HybridRetriever) -> None:
    results = await retriever.search("refund limit per invoice", tier=None, k=10)
    assert results and all(r.tiers == ["all"] for r in results)


@pytest.mark.asyncio(loop_scope="module")
async def test_scores_are_populated(retriever: HybridRetriever) -> None:
    results = await retriever.search("Pro monthly refund within 30 days", tier="pro")
    assert results
    for r in results:
        assert 0.0 <= r.cosine_similarity <= 1.0
        assert r.rrf_score > 0
    assert [r.rrf_score for r in results] == sorted((r.rrf_score for r in results), reverse=True)
