"""
Tests the budget tracker: spend accumulates correctly, the 80% warning
threshold fires, and going over the limit actually blocks. Uses fakeredis
so no real Redis server is needed to run these.
"""
import asyncio

import fakeredis.aioredis

from app.core.budget import BudgetTracker


def test_spend_accumulates_and_blocks_over_limit():
    async def run():
        redis_client = fakeredis.aioredis.FakeRedis(decode_responses=True)
        tracker = BudgetTracker(redis_client)

        # Fresh team: no spend yet, well under a $1.00 limit.
        status = await tracker.check("team-x", daily_limit_usd=1.00)
        assert status.spent_usd == 0.0
        assert status.over_budget is False
        assert status.warning is False

        # Record some spend under the warning threshold.
        await tracker.record_spend("team-x", 0.30)
        status = await tracker.check("team-x", daily_limit_usd=1.00)
        assert abs(status.spent_usd - 0.30) < 1e-9
        assert status.warning is False

        # Push past 80% ($0.80 of $1.00) — should trigger the warning flag.
        await tracker.record_spend("team-x", 0.55)  # total now 0.85
        status = await tracker.check("team-x", daily_limit_usd=1.00)
        assert status.warning is True
        assert status.over_budget is False

        # Push over the limit entirely.
        await tracker.record_spend("team-x", 0.20)  # total now 1.05
        status = await tracker.check("team-x", daily_limit_usd=1.00)
        assert status.over_budget is True
        assert status.remaining_usd == 0.0  # clamped, never negative

    asyncio.run(run())


def test_free_requests_dont_touch_budget():
    async def run():
        redis_client = fakeredis.aioredis.FakeRedis(decode_responses=True)
        tracker = BudgetTracker(redis_client)

        # Ollama requests cost $0 — recording them shouldn't even create a key.
        await tracker.record_spend("team-y", 0.0)
        status = await tracker.check("team-y", daily_limit_usd=1.00)
        assert status.spent_usd == 0.0
        assert status.over_budget is False

    asyncio.run(run())


def test_teams_have_independent_budgets():
    async def run():
        redis_client = fakeredis.aioredis.FakeRedis(decode_responses=True)
        tracker = BudgetTracker(redis_client)

        await tracker.record_spend("team-p", 0.90)
        status_p = await tracker.check("team-p", daily_limit_usd=1.00)
        status_q = await tracker.check("team-q", daily_limit_usd=1.00)

        assert status_p.spent_usd == 0.90
        assert status_q.spent_usd == 0.0, "team-q's budget should be untouched by team-p's spend"

    asyncio.run(run())


if __name__ == "__main__":
    test_spend_accumulates_and_blocks_over_limit()
    test_free_requests_dont_touch_budget()
    test_teams_have_independent_budgets()
    print("All Phase 2 budget tracker tests passed.")
