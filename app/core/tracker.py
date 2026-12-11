"""
Follows one request from arrival to outcome. However it ends (success, a
rejection, an outage, the caller hanging up), finish() is the single place
that writes it to budget, metrics and history, so the three can't disagree.
"""
from __future__ import annotations

import logging
import time
import uuid
from dataclasses import asdict

from redis.exceptions import RedisError

from app.core.budget import BudgetTracker
from app.core.metrics import (
    BUDGET_REJECTIONS,
    COST_TOTAL_USD,
    FALLBACK_SERVED_COUNT,
    RATE_LIMIT_REJECTIONS,
    REQUEST_COUNT,
    REQUEST_LATENCY_SECONDS,
)
from app.core.resilience import Attempt
from app.core.store import RequestRecord, Store
from app.core.teams import metrics_label

logger = logging.getLogger("gateway.tracker")


class RequestTracker:
    def __init__(self, team_id: str, tier: str, stream: bool, store: Store, budget: BudgetTracker):
        self.record = RequestRecord(id=uuid.uuid4().hex, team_id=team_id, tier=tier, stream=stream)
        self.attempts: list[Attempt] = []  # filled in by the resilience layer
        self._store = store
        self._budget = budget
        self._start = time.perf_counter()

    @property
    def id(self) -> str:
        return self.record.id

    def elapsed_ms(self) -> float:
        return (time.perf_counter() - self._start) * 1000

    def mark_first_token(self) -> None:
        self.record.first_token_ms = self.elapsed_ms()

    async def finish(self, outcome: str, status_code: int, **details) -> None:
        """`details` are RequestRecord fields: provider, model, cost_usd, ..."""
        r = self.record
        r.outcome, r.status_code, r.latency_ms = outcome, status_code, self.elapsed_ms()
        for name, value in details.items():
            setattr(r, name, value)
        r.attempts = [asdict(a) for a in self.attempts]
        if r.provider is None and self.attempts:  # nobody served it; name the last one tried
            r.provider, r.model = self.attempts[-1].provider, self.attempts[-1].model

        self._count()
        try:
            await self._budget.record_spend(r.team_id, r.cost_usd)
        except RedisError:
            # The answer already exists and was paid for; throwing it away
            # now would help nobody. The cost is still in the history.
            logger.exception(f"could not record ${r.cost_usd:.6f} spend for team {r.team_id}")
        await self._store.record_request(r)

    def _count(self) -> None:
        r, team = self.record, metrics_label(self.record.team_id)
        REQUEST_COUNT.labels(
            team_id=team, tier=r.tier, provider=r.provider or "n/a", model=r.model or "n/a", outcome=r.outcome
        ).inc()
        if r.outcome == "success":
            REQUEST_LATENCY_SECONDS.labels(team_id=team, tier=r.tier, provider=r.provider).observe(r.latency_ms / 1000)
        elif r.outcome == "rate_limited":
            RATE_LIMIT_REJECTIONS.labels(team_id=team).inc()
        elif r.outcome == "budget_exceeded":
            BUDGET_REJECTIONS.labels(team_id=team).inc()
        if r.cost_usd > 0:
            COST_TOTAL_USD.labels(team_id=team, provider=r.provider, model=r.model).inc(r.cost_usd)
        if r.served_by_fallback:
            FALLBACK_SERVED_COUNT.labels(team_id=team, tier=r.tier).inc()
