"""Redis-backed rate limiting and per-session guards.

- Token bucket (atomic Lua script, shared by every API worker): smooth limits with bursts.
- Turn lock: one in-flight agent turn per session (prevents double-submit races that would
  interleave two graph runs on the same checkpoint thread).
- Cost budget: estimated USD spent per session; stops runaway loops or abuse.

If Redis is unreachable we fail *open* and log — availability over strictness for a
support channel; the per-request LLM timeouts still bound cost.
"""

from __future__ import annotations

import contextlib
import time
from dataclasses import dataclass

import structlog
from redis.exceptions import RedisError

from app.core.config import get_settings
from app.core.redis import get_redis

log = structlog.get_logger()

_TOKEN_BUCKET = """
local key      = KEYS[1]
local rate     = tonumber(ARGV[1])   -- tokens per second
local capacity = tonumber(ARGV[2])
local now      = tonumber(ARGV[3])
local cost     = tonumber(ARGV[4])
local state  = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = tonumber(state[1]) or capacity
local ts     = tonumber(state[2]) or now
tokens = math.min(capacity, tokens + math.max(0, now - ts) * rate)
local allowed, retry_after = 0, 0
if tokens >= cost then
  tokens = tokens - cost
  allowed = 1
else
  retry_after = (cost - tokens) / rate
end
redis.call('HSET', key, 'tokens', tokens, 'ts', now)
redis.call('EXPIRE', key, math.ceil(capacity / rate) * 2 + 1)
return {allowed, tostring(retry_after)}
"""


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    retry_after_s: float = 0.0
    reason: str = ""


async def check_bucket(key: str, per_minute: float, burst: float | None = None) -> Verdict:
    try:
        allowed, retry = await get_redis().eval(
            _TOKEN_BUCKET,
            1,
            f"rl:{key}",
            per_minute / 60.0,
            burst or per_minute,
            time.time(),
            1,
        )
    except RedisError as exc:
        log.warning("ratelimit.redis_unavailable", error=str(exc))
        return Verdict(True)
    if int(allowed):
        return Verdict(True)
    return Verdict(False, round(float(retry), 1), "rate_limited")


async def acquire_turn_lock(session_id: str, ttl_s: int = 180) -> bool:
    try:
        return bool(await get_redis().set(f"turn:{session_id}", "1", nx=True, ex=ttl_s))
    except RedisError:
        return True


async def release_turn_lock(session_id: str) -> None:
    with contextlib.suppress(RedisError):
        await get_redis().delete(f"turn:{session_id}")


def _day_key() -> str:
    return "cost:global:" + time.strftime("%Y-%m-%d", time.gmtime())


async def add_session_cost(session_id: str, usd: float) -> float:
    """Adds to the session's spend and to today's global spend (UTC)."""
    try:
        r = get_redis()
        total = float(await r.incrbyfloat(f"cost:{session_id}", usd))
        await r.expire(f"cost:{session_id}", 60 * 60 * 24)
        await r.incrbyfloat(_day_key(), usd)
        await r.expire(_day_key(), 60 * 60 * 48)
        return total
    except RedisError:
        return 0.0


async def global_cost_today() -> float:
    try:
        return float(await get_redis().get(_day_key()) or 0.0)
    except RedisError:
        return 0.0


async def daily_budget_exhausted() -> bool:
    """Public-demo kill switch: once today's total spend reaches DAILY_COST_BUDGET_USD,
    new turns and voice sessions are refused until midnight UTC (0 disables the cap)."""
    budget = get_settings().daily_cost_budget_usd
    return budget > 0 and await global_cost_today() >= budget


async def session_cost(session_id: str) -> float:
    try:
        value = await get_redis().get(f"cost:{session_id}")
        return float(value or 0.0)
    except RedisError:
        return 0.0
