"""Fault injection for demos and resilience tests.

The UI's chaos panel sends an `x-chaos` header (JSON); it is honoured only when
CHAOS_ENABLED=true. Config lives in a ContextVar so it is scoped to one request.
"""

from __future__ import annotations

import json
from contextvars import ContextVar
from typing import Literal

from pydantic import BaseModel, Field

from app.core.config import get_settings


class ChaosConfig(BaseModel):
    # Tool names that fail. "once" = first attempt fails (shows retry), "always" = hard fail.
    fail_tools: dict[str, Literal["once", "always"]] = Field(default_factory=dict)
    # timeout / rate_limit hit the primary model only (→ fallback model takes over);
    # outage fails every model on the agent call (→ error card + retry from checkpoint).
    llm_fault: Literal["none", "timeout", "rate_limit", "outage"] = "none"
    slow_retrieval_ms: int = 0


_chaos: ContextVar[ChaosConfig] = ContextVar("chaos", default=ChaosConfig())  # noqa: B039


def set_chaos_from_header(raw: str | None) -> None:
    if not raw or not get_settings().chaos_enabled:
        _chaos.set(ChaosConfig())
        return
    try:
        _chaos.set(ChaosConfig.model_validate(json.loads(raw)))
    except (ValueError, TypeError):
        _chaos.set(ChaosConfig())


def set_chaos(config: ChaosConfig) -> None:
    _chaos.set(config)


def chaos() -> ChaosConfig:
    return _chaos.get()
