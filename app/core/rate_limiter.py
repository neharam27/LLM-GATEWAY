"""
Redis-backed token bucket rate limiter.

Why Lua instead of plain Python read-modify-write:
Rate limiting must be atomic. If we did this in Python as three separate
Redis calls (GET tokens, compute new value, SET tokens), two concurrent
requests could both read "1 token left," both decide they're allowed, and
both proceed — the classic check-then-act race condition. The Lua script
below runs as a single atomic unit inside Redis itself, so there's no
window for a race no matter how many requests arrive simultaneously.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

import redis.asyncio as redis

# KEYS[1] = bucket key (e.g. "ratelimit:team-test")
# ARGV[1] = capacity (max tokens the bucket can hold, i.e. burst_capacity)
# ARGV[2] = refill_rate (tokens added per second, i.e. requests_per_minute / 60)
# ARGV[3] = now (current unix timestamp, passed in so this stays testable
#           and deterministic rather than depending on Redis server clock)
# ARGV[4] = cost (tokens this request consumes; normally 1)
#
# Returns: {allowed (1/0), tokens_remaining, retry_after_seconds}
TOKEN_BUCKET_LUA = """
local bucket_key = KEYS[1]
local capacity = tonumber(ARGV[1])
local refill_rate = tonumber(ARGV[2])
local now = tonumber(ARGV[3])
local cost = tonumber(ARGV[4])

local bucket = redis.call("HMGET", bucket_key, "tokens", "last_refill")
local tokens = tonumber(bucket[1])
local last_refill = tonumber(bucket[2])

if tokens == nil then
    -- First time we've seen this team: bucket starts full.
    tokens = capacity
    last_refill = now
end

-- Refill based on elapsed time since we last touched this bucket.
local elapsed = math.max(0, now - last_refill)
tokens = math.min(capacity, tokens + elapsed * refill_rate)

local allowed = 0
local retry_after = 0

if tokens >= cost then
    tokens = tokens - cost
    allowed = 1
else
    -- Not enough tokens: tell the caller how long until there will be.
    local deficit = cost - tokens
    retry_after = deficit / refill_rate
end

redis.call("HMSET", bucket_key, "tokens", tokens, "last_refill", now)
redis.call("EXPIRE", bucket_key, 3600)  -- clean up idle teams after 1hr

return {allowed, tostring(tokens), tostring(retry_after)}
"""


@dataclass
class RateLimitResult:
    allowed: bool
    tokens_remaining: float
    retry_after_seconds: float


class TokenBucketRateLimiter:
    def __init__(self, redis_client: redis.Redis):
        self.redis = redis_client
        self._script = self.redis.register_script(TOKEN_BUCKET_LUA)

    async def check(self, team_id: str, capacity: int, requests_per_minute: int, cost: float = 1.0) -> RateLimitResult:
        refill_rate = requests_per_minute / 60.0
        now = time.time()

        result = await self._script(
            keys=[f"ratelimit:{team_id}"],
            args=[capacity, refill_rate, now, cost],
        )
        allowed, tokens_remaining, retry_after = result
        return RateLimitResult(
            allowed=bool(int(allowed)),
            tokens_remaining=float(tokens_remaining),
            retry_after_seconds=float(retry_after),
        )

    async def peek(self, team_id: str, capacity: int, requests_per_minute: int) -> float:
        """Tokens available right now, without consuming any. For display
        only — enforcement always goes through check()."""
        tokens, last_refill = await self.redis.hmget(f"ratelimit:{team_id}", "tokens", "last_refill")
        if tokens is None or last_refill is None:
            return float(capacity)
        elapsed = max(0.0, time.time() - float(last_refill))
        return min(float(capacity), float(tokens) + elapsed * requests_per_minute / 60.0)
