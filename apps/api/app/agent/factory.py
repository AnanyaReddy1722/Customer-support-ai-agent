"""Builds the production AgentRuntime: OpenAI LLM, tool registry, pgvector retriever and
a Postgres-backed LangGraph checkpointer (so sessions survive restarts and deploys)."""

from __future__ import annotations

from typing import Any

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.agent.graph import AgentDeps, build_graph
from app.agent.runtime import AgentRuntime
from app.core.config import get_settings
from app.db.pool import get_pool
from app.llm.client import OpenAIChatClient
from app.rag.embeddings import get_embedder
from app.rag.retriever import HybridRetriever
from app.tools import build_registry

_checkpoint_pool: AsyncConnectionPool[Any] | None = None
_runtime: AgentRuntime | None = None
_deps: AgentDeps | None = None


async def init_runtime() -> AgentRuntime:
    global _checkpoint_pool, _runtime, _deps
    if _runtime is not None:
        return _runtime
    _checkpoint_pool = AsyncConnectionPool(
        conninfo=get_settings().database_url,
        max_size=10,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    await _checkpoint_pool.open(wait=True, timeout=15)
    checkpointer = AsyncPostgresSaver(_checkpoint_pool)
    await checkpointer.setup()  # idempotent: creates checkpoint tables on first boot

    pool = get_pool()
    deps = AgentDeps(
        llm=OpenAIChatClient(),
        registry=build_registry(),
        pool=pool,
        retriever=HybridRetriever(pool, get_embedder()),
    )
    _deps = deps
    _runtime = AgentRuntime(build_graph(deps, checkpointer), pool=pool)
    return _runtime


def get_deps() -> AgentDeps:
    if _deps is None:
        raise RuntimeError("Agent deps not initialised")
    return _deps


def get_runtime() -> AgentRuntime:
    if _runtime is None:
        raise RuntimeError("Agent runtime not initialised")
    return _runtime


async def close_runtime() -> None:
    global _checkpoint_pool, _runtime, _deps
    if _checkpoint_pool is not None:
        await _checkpoint_pool.close()
    _checkpoint_pool, _runtime, _deps = None, None, None
