"""Resilient LLM client.

- Streams tokens (for the user-facing answer) and accumulates streamed tool calls.
- Retries 429 / timeout / 5xx with exponential backoff + jitter, but only *before the
  first token* — once text has reached the user, a retry would duplicate it.
- Falls back to a secondary model when the primary keeps failing.
- Circuit breaker: after N consecutive primary failures, skip straight to the fallback
  for a cool-down period instead of making every user wait through the retries.
- Every call reports tokens, cost, latency and time-to-first-token via LLMUsage events.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import openai
import structlog
from openai import AsyncOpenAI

from app.agent.events import Emitter, LLMUsage, null_emitter
from app.core.chaos import chaos
from app.core.config import get_settings
from app.llm.pricing import cost_usd
from app.observability.tracer import annotate, current_trace, trace_span

log = structlog.get_logger()

Purpose = Literal["agent", "classify", "judge"]


class LLMError(Exception):
    def __init__(self, code: str, message: str, retryable: bool) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class LLMUnavailable(LLMError):
    """Primary and fallback both failed — the API layer turns this into a UI error state."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON string from the model

    def parsed_args(self) -> dict[str, Any]:
        try:
            value = json.loads(self.arguments or "{}")
        except json.JSONDecodeError:
            return {}
        return value if isinstance(value, dict) else {}


@dataclass
class LLMResult:
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    ttft_ms: float | None = None
    fallback: bool = False


class LLM(Protocol):
    async def complete(
        self,
        *,
        purpose: Purpose,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        json_mode: bool = False,
        on_token: Callable[[str], None] | None = None,
        emit: Emitter = null_emitter,
    ) -> LLMResult: ...


def model_params(model: str) -> dict[str, Any]:
    """Per-family sampling params. GPT-5.x are reasoning models: they reject `temperature`,
    and in Chat Completions function tools require reasoning_effort="none" (also the
    lowest-latency setting, which is what a support agent wants)."""
    if model.startswith("gpt-5"):
        return {"reasoning_effort": "none"}
    return {"temperature": 0.2}


class CircuitBreaker:
    def __init__(self, threshold: int = 3, cooldown_s: float = 30.0) -> None:
        self.threshold = threshold
        self.cooldown_s = cooldown_s
        self.failures = 0
        self.opened_at: float | None = None

    @property
    def open(self) -> bool:
        if self.opened_at is None:
            return False
        if time.monotonic() - self.opened_at > self.cooldown_s:
            self.opened_at, self.failures = None, 0  # half-open: try the primary again
            return False
        return True

    def record(self, ok: bool) -> None:
        if ok:
            self.failures, self.opened_at = 0, None
            return
        self.failures += 1
        if self.failures >= self.threshold:
            self.opened_at = time.monotonic()


def _map_openai_error(exc: Exception) -> LLMError:
    if isinstance(exc, openai.RateLimitError):
        return LLMError("rate_limited", "The AI provider is rate limiting requests.", True)
    if isinstance(exc, openai.APITimeoutError | asyncio.TimeoutError):
        return LLMError("timeout", "The AI provider timed out.", True)
    if isinstance(exc, openai.APIConnectionError):
        return LLMError("connection", "Could not reach the AI provider.", True)
    if isinstance(exc, openai.InternalServerError):
        return LLMError("upstream_5xx", "The AI provider had an internal error.", True)
    if isinstance(exc, openai.APIStatusError):
        return LLMError(f"http_{exc.status_code}", str(exc.message), False)
    return LLMError("unknown", str(exc), False)


class OpenAIChatClient:
    def __init__(
        self,
        client: AsyncOpenAI | None = None,
        max_attempts: int = 3,
        first_token_timeout_s: float = 10.0,
        total_timeout_s: float = 45.0,
    ) -> None:
        s = get_settings()
        self.client = client or AsyncOpenAI(
            api_key=s.openai_api_key or "missing-key", max_retries=0, timeout=30.0
        )
        self.primary = s.llm_model
        self.fallback = s.llm_fallback_model
        self.judge = s.llm_judge_model
        self.classifier = s.llm_classifier_model
        self.max_attempts = max_attempts
        self.first_token_timeout_s = first_token_timeout_s
        self.total_timeout_s = total_timeout_s
        self.breaker = CircuitBreaker()
        # Injected faults must never trip the breaker real users share: a session running
        # chaos gets its own breaker, so the demo still shows it opening.
        self._chaos_breakers: dict[str, CircuitBreaker] = {}

    def _breaker(self) -> CircuitBreaker:
        if chaos().llm_fault == "none":
            return self.breaker
        trace = current_trace()
        key = trace.session_id if trace else "_chaos"
        if len(self._chaos_breakers) > 1000:
            self._chaos_breakers.clear()
        return self._chaos_breakers.setdefault(key, CircuitBreaker())

    async def complete(
        self,
        *,
        purpose: Purpose,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        json_mode: bool = False,
        on_token: Callable[[str], None] | None = None,
        emit: Emitter = null_emitter,
    ) -> LLMResult:
        primary = {"agent": self.primary, "judge": self.judge, "classify": self.classifier}[purpose]
        breaker = self._breaker()
        plan: list[tuple[str, bool]] = []
        if not (purpose == "agent" and breaker.open):
            plan.append((primary, False))
        if self.fallback != primary:
            plan.append((self.fallback, True))

        last: LLMError | None = None
        for model, is_fallback in plan:
            for attempt in range(1, self.max_attempts + 1):
                streamed_any = False

                def _tok(t: str) -> None:
                    nonlocal streamed_any
                    streamed_any = True
                    if on_token:
                        on_token(t)

                result: LLMResult | None = None
                err: LLMError | None = None
                # One span per attempt, so retries and fallbacks are visible in the trace.
                with trace_span(
                    "llm",
                    f"{purpose} · {model}",
                    purpose=purpose,
                    model=model,
                    attempt=attempt,
                    fallback=is_fallback,
                    messages=messages,
                    tools=[t["function"]["name"] for t in tools or []],
                ) as sp:
                    try:
                        result = await asyncio.wait_for(
                            self._call(
                                model, messages, tools, json_mode, _tok, is_fallback, purpose
                            ),
                            timeout=self.total_timeout_s,
                        )
                    except (TimeoutError, LLMError, openai.OpenAIError) as exc:
                        err = exc if isinstance(exc, LLMError) else _map_openai_error(exc)
                        if sp is not None:
                            sp.status = "error"
                        annotate(sp, error=err.code, error_message=str(err))
                    else:
                        annotate(
                            sp,
                            model=result.model,
                            input_tokens=result.input_tokens,
                            output_tokens=result.output_tokens,
                            cost_usd=result.cost_usd,
                            ttft_ms=result.ttft_ms,
                            output=result.content,
                            tool_calls=[
                                {"name": c.name, "arguments": c.arguments}
                                for c in result.tool_calls
                            ],
                        )
                if err is not None or result is None:
                    assert err is not None
                    last = err
                    if purpose == "agent" and not is_fallback:
                        breaker.record(ok=False)
                    log.warning("llm.error", model=model, attempt=attempt, code=err.code)
                    if streamed_any:
                        # Text already reached the user: retrying or falling back would
                        # duplicate it. Surface a retryable error; the UI offers "Retry".
                        raise LLMUnavailable("interrupted_stream", str(err), True) from err
                    if not err.retryable:
                        break
                    if attempt < self.max_attempts:
                        await asyncio.sleep(min(0.5 * 2 ** (attempt - 1), 4.0))
                    continue
                if purpose == "agent" and not is_fallback:
                    breaker.record(ok=True)
                emit(
                    LLMUsage(
                        purpose=purpose,
                        model=result.model,
                        input_tokens=result.input_tokens,
                        output_tokens=result.output_tokens,
                        cost_usd=result.cost_usd,
                        latency_ms=result.latency_ms,
                        ttft_ms=result.ttft_ms,
                        fallback=is_fallback,
                    )
                )
                return result
            if last is not None and not last.retryable:
                break
        raise LLMUnavailable(
            last.code if last else "unavailable",
            last.args[0] if last else "No model available",
            last.retryable if last else True,
        )

    async def _call(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        json_mode: bool,
        on_token: Callable[[str], None],
        is_fallback: bool,
        purpose: Purpose = "agent",
    ) -> LLMResult:
        fault = chaos().llm_fault
        if fault == "outage" and purpose == "agent":
            raise LLMError("upstream_5xx", "Simulated provider outage (chaos)", True)
        if not is_fallback and fault == "timeout":
            await asyncio.sleep(0.3)
            raise LLMError("timeout", "Simulated LLM timeout (chaos)", True)
        if not is_fallback and fault == "rate_limit":
            raise LLMError("rate_limited", "Simulated 429 (chaos)", True)

        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": True,
            "stream_options": {"include_usage": True},
            **model_params(model),
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["parallel_tool_calls"] = False  # deterministic, ordered tool chains
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}

        started = time.perf_counter()
        ttft: float | None = None
        content: list[str] = []
        calls: dict[int, ToolCall] = {}
        usage = None
        resolved_model = model

        stream = await self.client.chat.completions.create(**kwargs)
        iterator = stream.__aiter__()
        while True:
            timeout = self.first_token_timeout_s if ttft is None else self.total_timeout_s
            try:
                chunk = await asyncio.wait_for(iterator.__anext__(), timeout=timeout)
            except StopAsyncIteration:
                break
            resolved_model = chunk.model or resolved_model
            if chunk.usage:
                usage = chunk.usage
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if ttft is None and (delta.content or delta.tool_calls):
                ttft = (time.perf_counter() - started) * 1000
            if delta.content:
                content.append(delta.content)
                on_token(delta.content)
            for tc in delta.tool_calls or []:
                slot = calls.setdefault(tc.index, ToolCall(id="", name="", arguments=""))
                if tc.id:
                    slot.id = tc.id
                if tc.function and tc.function.name:
                    slot.name += tc.function.name
                if tc.function and tc.function.arguments:
                    slot.arguments += tc.function.arguments

        in_tok = usage.prompt_tokens if usage else 0
        out_tok = usage.completion_tokens if usage else 0
        cached = 0
        if usage and usage.prompt_tokens_details:
            cached = usage.prompt_tokens_details.cached_tokens or 0
        return LLMResult(
            content="".join(content),
            tool_calls=[calls[i] for i in sorted(calls)],
            model=resolved_model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=cost_usd(resolved_model, in_tok, out_tok, cached),
            latency_ms=(time.perf_counter() - started) * 1000,
            ttft_ms=ttft,
            fallback=is_fallback,
        )
