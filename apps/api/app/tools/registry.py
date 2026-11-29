"""Single tool registry shared by the chat agent and the voice relay.

execute() is the only way a tool runs. It handles, uniformly for every tool:
argument validation → identity gate → chaos injection → timeout → bounded retries
(read-only tools only) → step_start / step_end events → structured error payloads.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass
from typing import Any

import structlog
from pydantic import ValidationError

from app.agent.events import StepEnd, StepStart
from app.core.chaos import chaos
from app.observability.tracer import annotate, trace_span
from app.tools.base import Tool, ToolContext, ToolError, ToolResult

log = structlog.get_logger()

MAX_READ_ATTEMPTS = 3


@dataclass
class ToolOutcome:
    name: str
    ok: bool
    payload: dict[str, Any]  # what the LLM sees (JSON-serialisable)
    summary: str
    duration_ms: float
    attempts: int
    state_update: dict[str, Any]
    error: ToolError | None = None

    def as_message_content(self) -> str:
        return json.dumps(self.payload, default=str)


class ToolRegistry:
    def __init__(self, tools: list[Tool[Any]]) -> None:
        self._tools = {t.name: t for t in tools}

    def get(self, name: str) -> Tool[Any] | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools)

    def openai_schemas(self) -> list[dict[str, Any]]:
        return [t.openai_schema() for t in self._tools.values()]

    def parse_args(self, name: str, raw: dict[str, Any]) -> Any:
        tool = self._tools.get(name)
        if tool is None:
            raise ToolError("unknown_tool", f"No tool named {name!r}.")
        try:
            return tool.args_model.model_validate(raw)
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(map(str, e['loc'])) or 'args'}: {e['msg']}" for e in exc.errors()
            )
            raise ToolError("invalid_arguments", f"Invalid arguments: {problems}") from exc

    async def precheck(
        self, name: str, raw_args: dict[str, Any], ctx: ToolContext
    ) -> tuple[str, str]:
        tool = self._tools[name]
        args = self.parse_args(name, raw_args)
        if tool.requires_verified and ctx.customer is None:
            raise ToolError("identity_not_verified", "Verify the customer's identity first.")
        return await tool.precheck(args, ctx)

    async def execute(self, name: str, raw_args: dict[str, Any], ctx: ToolContext) -> ToolOutcome:
        with trace_span("tool", name, args=raw_args, modality=ctx.modality) as sp:
            outcome = await self._execute(name, raw_args, ctx)
            if sp is not None and not outcome.ok:
                sp.status = "error"
            annotate(sp, result=outcome.payload, attempts=outcome.attempts, summary=outcome.summary)
            return outcome

    async def _execute(self, name: str, raw_args: dict[str, Any], ctx: ToolContext) -> ToolOutcome:
        step_id = f"tool_{uuid.uuid4().hex[:8]}"
        tool = self._tools.get(name)
        label = tool.label if tool else name
        ctx.emit(StepStart(step_id=step_id, kind="tool", name=name, label=label))
        started = time.perf_counter()
        attempts = 0

        def finish(outcome: ToolOutcome) -> ToolOutcome:
            ctx.emit(
                StepEnd(
                    step_id=step_id,
                    status="ok" if outcome.ok else "error",
                    duration_ms=outcome.duration_ms,
                    summary=outcome.summary,
                    attempt=outcome.attempts,
                )
            )
            log.info(
                "tool.done",
                tool=name,
                ok=outcome.ok,
                attempts=outcome.attempts,
                ms=round(outcome.duration_ms),
            )
            return outcome

        def fail(err: ToolError) -> ToolOutcome:
            return finish(
                ToolOutcome(
                    name=name,
                    ok=False,
                    payload=err.to_payload(),
                    summary=err.message,
                    duration_ms=(time.perf_counter() - started) * 1000,
                    attempts=max(attempts, 1),
                    state_update={},
                    error=err,
                )
            )

        try:
            if tool is None:
                raise ToolError("unknown_tool", f"No tool named {name!r}.")
            args = self.parse_args(name, raw_args)
            if tool.requires_verified and ctx.customer is None:
                raise ToolError(
                    "identity_not_verified",
                    "The customer's identity must be verified with verify_customer first.",
                )
        except ToolError as err:
            return fail(err)

        max_attempts = MAX_READ_ATTEMPTS if tool.read_only else 1
        while True:
            attempts += 1
            error: ToolError
            try:
                self._inject_chaos(name, attempts)
                result: ToolResult = await asyncio.wait_for(tool.run(args, ctx), tool.timeout_s)
            except TimeoutError:
                error = ToolError("tool_timeout", f"{label} timed out.", retryable=True)
            except ToolError as e:
                error = e
            except Exception as e:
                log.exception("tool.crash", tool=name)
                error = ToolError(
                    "tool_crashed",
                    f"{label} failed unexpectedly: {type(e).__name__}",
                    retryable=False,
                )
            else:
                return finish(
                    ToolOutcome(
                        name=name,
                        ok=True,
                        payload={"ok": True, **result.data},
                        summary=result.summary,
                        duration_ms=(time.perf_counter() - started) * 1000,
                        attempts=attempts,
                        state_update=result.state_update,
                    )
                )
            if not error.retryable or attempts >= max_attempts:
                return fail(error)
            ctx.emit(
                StepEnd(
                    step_id=step_id,
                    status="retrying",
                    duration_ms=(time.perf_counter() - started) * 1000,
                    summary=f"{error.message} Retrying…",
                    attempt=attempts,
                )
            )
            await asyncio.sleep(0.25 * 2 ** (attempts - 1))

    @staticmethod
    def _inject_chaos(name: str, attempt: int) -> None:
        mode = chaos().fail_tools.get(name)
        if mode == "always" or (mode == "once" and attempt == 1):
            raise ToolError(
                "upstream_unavailable",
                "The backing service is temporarily unavailable (simulated).",
                retryable=True,
            )
