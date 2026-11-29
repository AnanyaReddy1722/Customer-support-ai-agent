"""Shared fixtures for DB-backed tests (agent graph + chat API)."""

from __future__ import annotations

import os

# Tests run on the host, where compose services are on published localhost ports (the
# repo .env uses in-network hostnames). Must be set before app settings are loaded.
os.environ.setdefault("REDIS_URL", "redis://:change-me-too@127.0.0.1:6380/0")
os.environ.setdefault("DATABASE_URL", "postgresql://support:change-me@127.0.0.1:5440/support")
from collections.abc import AsyncIterator

import asyncpg
import pytest
import pytest_asyncio
from langgraph.checkpoint.memory import InMemorySaver
from pgvector.asyncpg import register_vector

import app.rag.guardrails as guardrails
from app.agent.graph import AgentDeps, build_graph
from app.agent.runtime import AgentRuntime
from app.core.chaos import ChaosConfig, set_chaos
from app.core.config import get_settings
from app.db.migrate import apply_migrations, seed_customers
from app.rag.chunker import chunk_directory
from app.rag.embeddings import HashingEmbedder
from app.rag.ingest import ingest
from app.rag.retriever import HybridRetriever
from app.tools import build_registry
from tests.scripted_llm import ScriptedLLM

DB_URL = os.environ.get(
    "TEST_AGENT_DATABASE_URL", "postgresql://support:change-me@127.0.0.1:5440/support_test_agent"
)


async def _init(conn: asyncpg.Connection) -> None:
    await register_vector(conn)


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def pool() -> AsyncIterator[asyncpg.Pool]:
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

    p = await asyncpg.create_pool(DB_URL, init=_init)
    await ingest(p, HashingEmbedder(), chunk_directory(get_settings().policies_dir))
    yield p
    await p.close()


@pytest_asyncio.fixture(loop_scope="session")
async def fresh_data(pool: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM refunds; DELETE FROM tickets; DELETE FROM account_audit_log"
        )
        await seed_customers(conn, get_settings().seed_dir / "customers.json")
    # The offline hashing embedder has a different similarity scale than OpenAI's.
    monkeypatch.setattr(get_settings(), "retrieval_min_similarity", 0.0)
    monkeypatch.setattr(guardrails, "SIM_FLOOR", 0.0)
    monkeypatch.setattr(guardrails, "SIM_CEIL", 0.05)
    set_chaos(ChaosConfig())


def make_deps(pool: asyncpg.Pool, llm: ScriptedLLM) -> AgentDeps:
    return AgentDeps(
        llm=llm,
        registry=build_registry(),
        pool=pool,
        retriever=HybridRetriever(pool, HashingEmbedder()),
    )


def make_runtime(pool: asyncpg.Pool, llm: ScriptedLLM) -> AgentRuntime:
    return make_runtime_and_deps(pool, llm)[0]


def make_runtime_and_deps(pool: asyncpg.Pool, llm: ScriptedLLM) -> tuple[AgentRuntime, AgentDeps]:
    deps = make_deps(pool, llm)
    return AgentRuntime(build_graph(deps, InMemorySaver()), pool=pool), deps
