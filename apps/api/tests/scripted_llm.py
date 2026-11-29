"""A deterministic stand-in for the LLM so graph tests run offline and reproducibly."""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable
from typing import Any

from app.agent.events import Emitter, null_emitter
from app.llm.client import LLMResult, Purpose, ToolCall
from app.observability.tracer import annotate, trace_span

Step = LLMResult | Exception | Callable[[list[dict[str, Any]]], LLMResult]
_ids = itertools.count(1)


def call(name: str, **args: Any) -> LLMResult:
    return LLMResult(
        content="",
        tool_calls=[ToolCall(id=f"call_{next(_ids)}", name=name, arguments=json.dumps(args))],
        model="scripted",
    )


def say(text: str) -> LLMResult:
    return LLMResult(content=text, model="scripted")


def intent(name: str, confidence: float = 0.95, needs_kb: bool = True) -> LLMResult:
    return say(
        json.dumps(
            {
                "intent": name,
                "confidence": confidence,
                "needs_knowledge_base": needs_kb,
                "reason": "test",
            }
        )
    )


def verdict(score: float = 1.0, unsupported: list[str] | None = None) -> LLMResult:
    """Judge output. `score` is kept for readability; the graph computes it from labels."""
    claims = [{"claim": c, "kind": "fact", "supported": False} for c in (unsupported or [])]
    if score > 0:
        claims.append({"claim": "supported fact", "kind": "fact", "supported": True})
    claims.append({"claim": "Anything else I can help with?", "kind": "other", "supported": True})
    return say(json.dumps({"claims": claims}))


class ScriptedLLM:
    def __init__(self, **script: list[Step]) -> None:
        self.queues: dict[str, list[Step]] = {k: list(v) for k, v in script.items()}
        self.calls: list[tuple[str, list[dict[str, Any]]]] = []

    def add(self, purpose: Purpose, *steps: Step) -> None:
        self.queues.setdefault(purpose, []).extend(steps)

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
        self.calls.append((purpose, messages))
        queue = self.queues.get(purpose) or []
        if not queue:
            raise AssertionError(f"ScriptedLLM: no scripted response left for {purpose!r}")
        step = queue.pop(0)
        # Mirror the real client: one "llm" span per call on the active trace.
        with trace_span("llm", f"{purpose} · scripted", purpose=purpose, messages=messages) as sp:
            if isinstance(step, Exception):
                if sp is not None:
                    sp.status = "error"
                raise step
            result = step(messages) if callable(step) else step
            annotate(
                sp,
                model="scripted",
                input_tokens=100,
                output_tokens=20,
                cost_usd=0.0001,
                output=result.content,
            )
        if on_token and result.content:
            for word in result.content.split(" "):
                on_token(word + " ")
        return result

    def remaining(self) -> dict[str, int]:
        return {k: len(v) for k, v in self.queues.items() if v}
