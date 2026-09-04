"""
Daily budget enforcement per team. Separate concern from rate limiting:
rate limiting caps how FAST a team can send requests; budgets cap how much
they can SPEND in total per day, regardless of speed.

Key design wrinkle: we don't know a request's exact cost until AFTER the
LLM responds (we don't know output token count in advance). So budget
checks happen in two steps:
  1. BEFORE the call: check if the team is already over budget (block if so)
  2. AFTER the call: record the actual cost so the next check sees it

This means a team can technically slip slightly over budget on the request
that pushes them over the line (their last allowed call might cost more
than the remaining headroom) — this is the same tradeoff every real
metered billing system makes, and it's fine because Phase 3's monitoring
will surface these events, not silently absorb them.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

import redis.asyncio as redis


def _seconds_until_midnight_utc() -> int:
    from datetime import timedelta
    now = datetime.now(timezone.utc)
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((tomorrow - now).total_seconds())


def _budget_key(team_id: str) -> str:
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return f"budget:{team_id}:{day}"


@dataclass
class BudgetStatus:
    spent_usd: float
    limit_usd: float
    over_budget: bool
    warning: bool  # True once spend crosses 80% of limit

    @property
    def remaining_usd(self) -> float:
        return max(0.0, self.limit_usd - self.spent_usd)


class BudgetTracker:
    def __init__(self, redis_client: redis.Redis):
        self.redis = redis_client

    async def check(self, team_id: str, daily_limit_usd: float) -> BudgetStatus:
        """Call BEFORE making the LLM request. Does not consume budget —
        just reports current status so the caller can decide to block."""
        key = _budget_key(team_id)
        raw = await self.redis.get(key)
        spent = float(raw) if raw is not None else 0.0

        return BudgetStatus(
            spent_usd=spent,
            limit_usd=daily_limit_usd,
            over_budget=spent >= daily_limit_usd,
            warning=spent >= daily_limit_usd * 0.8,
        )

    async def record_spend(self, team_id: str, cost_usd: float) -> None:
        """Call AFTER the LLM request completes, with its actual cost."""
        if cost_usd <= 0:
            return  # nothing to record for free (e.g. Ollama) requests
        key = _budget_key(team_id)
        # INCRBYFLOAT is atomic — safe under concurrent requests from the
        # same team without needing a Lua script here, since it's a single
        # Redis primitive rather than a read-modify-write in our own code.
        new_total = await self.redis.incrbyfloat(key, cost_usd)
        if float(new_total) == cost_usd:
            # First spend recorded today for this team — set expiry so the
            # key cleans itself up instead of accumulating forever.
            await self.redis.expire(key, _seconds_until_midnight_utc() + 60)
