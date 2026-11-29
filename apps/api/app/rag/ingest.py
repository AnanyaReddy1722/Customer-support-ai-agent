"""Idempotent knowledge-base ingestion.

Run: python -m app.rag.ingest [--force]

- Chunks every Markdown doc in data/policies.
- Only re-embeds chunks whose content hash changed (saves cost on re-runs).
- Deletes chunks that no longer exist (e.g. a section was removed).
"""

from __future__ import annotations

import argparse
import asyncio

import asyncpg
import structlog

from app.core.config import get_settings
from app.db.pool import close_pool, init_pool
from app.rag.chunker import chunk_directory
from app.rag.embeddings import Embedder, get_embedder
from app.rag.models import Chunk

log = structlog.get_logger()


async def ingest(
    pool: asyncpg.Pool, embedder: Embedder, chunks: list[Chunk], force: bool = False
) -> dict[str, int]:
    async with pool.acquire() as conn:
        existing = {
            r["id"]: r["content_hash"]
            for r in await conn.fetch("SELECT id, content_hash FROM kb_chunks")
        }

    to_embed = [c for c in chunks if force or existing.get(c.id) != c.content_hash]
    stale = set(existing) - {c.id for c in chunks}

    vectors = await embedder.embed([c.embed_text for c in to_embed]) if to_embed else []

    async with pool.acquire() as conn, conn.transaction():
        if stale:
            await conn.execute("DELETE FROM kb_chunks WHERE id = ANY($1::text[])", list(stale))
        for c, vec in zip(to_embed, vectors, strict=True):
            await conn.execute(
                """
                INSERT INTO kb_chunks (id, doc_id, doc_title, doc_type, section_path, tiers,
                    effective_date, version, ordinal, content, embed_text, token_count,
                    content_hash, embedding)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14)
                ON CONFLICT (id) DO UPDATE SET
                    doc_id = EXCLUDED.doc_id, doc_title = EXCLUDED.doc_title,
                    doc_type = EXCLUDED.doc_type, section_path = EXCLUDED.section_path,
                    tiers = EXCLUDED.tiers, effective_date = EXCLUDED.effective_date,
                    version = EXCLUDED.version, ordinal = EXCLUDED.ordinal,
                    content = EXCLUDED.content, embed_text = EXCLUDED.embed_text,
                    token_count = EXCLUDED.token_count, content_hash = EXCLUDED.content_hash,
                    embedding = EXCLUDED.embedding
                """,
                c.id,
                c.doc_id,
                c.doc_title,
                c.doc_type,
                c.section_path,
                list(c.tiers),
                c.effective_date,
                c.version,
                c.ordinal,
                c.content,
                c.embed_text,
                c.token_count,
                c.content_hash,
                vec,
            )
    stats = {
        "total": len(chunks),
        "embedded": len(to_embed),
        "unchanged": len(chunks) - len(to_embed),
        "deleted": len(stale),
        "embedded_tokens": sum(c.token_count for c in to_embed),
    }
    log.info("ingest.done", **stats)
    return stats


async def main(force: bool) -> None:
    settings = get_settings()
    chunks = chunk_directory(settings.policies_dir, settings.embedding_model)
    pool = await init_pool()
    try:
        await ingest(pool, get_embedder(), chunks, force=force)
    finally:
        await close_pool()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="re-embed every chunk")
    asyncio.run(main(parser.parse_args().force))
