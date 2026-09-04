"""
Tests the rate limiter's actual behavior — burst capacity, refill over
time, per-team isolation — using fakeredis (in-memory, same protocol as
real Redis). This proves the Lua script logic is correct without needing
a running Redis server, which matters both for CI and for anyone cloning
this repo who hasn't set Redis up yet.
"""
import asyncio

import fakeredis.aioredis

from app.core.rate_limiter import TokenBucketRateLimiter


def test_allows_requests_up_to_burst_capacity():
    async def run():
        redis_client = fakeredis.aioredis.FakeRedis(decode_responses=True)
        limiter = TokenBucketRateLimiter(redis_client)

        # capacity=5: the first 5 requests should all succeed instantly,
        # simulating a team that's been idle and now bursts.
        results = []
        for _ in range(5):
            r = await limiter.check("team-a", capacity=5, requests_per_minute=60)
            results.append(r.allowed)

        assert all(results), f"expected all 5 burst requests to succeed, got {results}"

        # The 6th request, arriving immediately, should be rejected — the
        # bucket is empty and refill_rate (60/60=1 token/sec) hasn't had
        # time to add anything back yet.
        r6 = await limiter.check("team-a", capacity=5, requests_per_minute=60)
        assert r6.allowed is False
        assert r6.retry_after_seconds > 0

    asyncio.run(run())


def test_refills_over_time():
    async def run():
        redis_client = fakeredis.aioredis.FakeRedis(decode_responses=True)
        limiter = TokenBucketRateLimiter(redis_client)

        # Drain the bucket completely (capacity=2).
        await limiter.check("team-b", capacity=2, requests_per_minute=60)
        await limiter.check("team-b", capacity=2, requests_per_minute=60)
        drained = await limiter.check("team-b", capacity=2, requests_per_minute=60)
        assert drained.allowed is False

        # Wait past the refill window: refill_rate = 1 token/sec, so
        # waiting 1.1s should add back at least 1 token.
        await asyncio.sleep(1.1)

        refilled = await limiter.check("team-b", capacity=2, requests_per_minute=60)
        assert refilled.allowed is True, "expected bucket to have refilled after waiting"

    asyncio.run(run())


def test_teams_are_isolated():
    async def run():
        redis_client = fakeredis.aioredis.FakeRedis(decode_responses=True)
        limiter = TokenBucketRateLimiter(redis_client)

        # Drain team-c completely.
        await limiter.check("team-c", capacity=1, requests_per_minute=60)
        drained = await limiter.check("team-c", capacity=1, requests_per_minute=60)
        assert drained.allowed is False

        # team-d should be completely unaffected — separate bucket key.
        fresh = await limiter.check("team-d", capacity=1, requests_per_minute=60)
        assert fresh.allowed is True, "a different team's bucket should not be affected"

    asyncio.run(run())


if __name__ == "__main__":
    test_allows_requests_up_to_burst_capacity()
    test_refills_over_time()
    test_teams_are_isolated()
    print("All Phase 2 rate limiter tests passed.")
