"""Resilience behaviour of the LLM client that doesn't need a network."""

from __future__ import annotations

from typing import Any

from app.core.chaos import ChaosConfig, set_chaos
from app.llm.client import OpenAIChatClient
from app.observability.tracer import TurnTrace, start_trace


def _client() -> OpenAIChatClient:
    dummy: Any = object()  # never called in these tests
    return OpenAIChatClient(client=dummy)


def test_injected_faults_never_trip_the_shared_breaker() -> None:
    c = _client()
    set_chaos(ChaosConfig(llm_fault="rate_limit"))
    start_trace(TurnTrace(session_id="chaos-session"))
    sandbox = c._breaker()
    assert sandbox is not c.breaker
    for _ in range(3):
        sandbox.record(ok=False)
    assert sandbox.open  # the chaos session still sees its breaker open (demo)
    assert not c.breaker.open  # ...while real traffic keeps using the primary model

    start_trace(TurnTrace(session_id="other-chaos-session"))
    assert not c._breaker().open  # chaos sessions don't share a sandbox either

    set_chaos(ChaosConfig())
    assert c._breaker() is c.breaker


def test_breaker_half_opens_after_cooldown() -> None:
    c = _client()
    b = c.breaker
    for _ in range(3):
        b.record(ok=False)
    assert b.open
    assert b.opened_at is not None
    b.opened_at -= b.cooldown_s + 1  # pretend the cooldown elapsed
    assert not b.open  # half-open → the primary is tried again
    assert b.failures == 0
