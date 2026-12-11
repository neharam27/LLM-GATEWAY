"""
Overhead benchmark server: runs the REAL gateway (real FastAPI app, real
rate limiter, real budget tracker, real resilience layer, real metrics —
everything from Phases 1-6) but with an INSTANT fake provider substituted
in place of Ollama/OpenAI.

Why this exists: `scripts/load_test.py` run against your real gateway
measures end-to-end latency, which is dominated by actual LLM inference
time (seconds) — that's a real and honest number, but it tells you about
your laptop's model-serving speed, not about the gateway's own overhead.
This script isolates the second question: "how much latency does the
gateway ITSELF add, on top of whatever the LLM call takes?"

Usage:
    python scripts/overhead_benchmark_server.py
    # in another terminal:
    python scripts/load_test.py --url http://localhost:8001 --requests 200 --concurrency 30

Compare the resulting P50/P95/P99 against your real-gateway run — the gap
between the two is a reasonable estimate of pure gateway overhead versus
real model latency.
"""
import os

os.environ["GATEWAY_DB_PATH"] = ":memory:"  # keep benchmark traffic out of the real history

import fakeredis.aioredis
import uvicorn

import app.main as gateway
from app.core.budget import BudgetTracker
from app.core.circuit_breaker import CircuitBreakerRegistry
from app.core.rate_limiter import TokenBucketRateLimiter
from app.core.registry import ModelRegistry, ModelTarget
from app.core.teams import TEAM_CONFIGS, TeamConfig
from app.providers.base import LLMProvider


class InstantProvider(LLMProvider):
    """Returns immediately with a canned response — isolates gateway
    overhead from real network/inference latency."""
    name = "instant"
    input_price_per_1m = 0.0
    output_price_per_1m = 0.0

    async def _call(self, request, model_id):
        return "benchmark response", 10, 5, "stop"

    async def health_check(self) -> bool:
        return True


def setup():
    # Fresh in-memory Redis — this benchmark run's rate limit/budget state
    # doesn't need to persist or interact with your real gateway's state.
    fake_redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    gateway.rate_limiter = TokenBucketRateLimiter(fake_redis)
    gateway.budget_tracker = BudgetTracker(fake_redis)
    gateway.circuit_breakers = CircuitBreakerRegistry(failure_threshold=1000, reset_timeout_seconds=5.0)

    # Deliberately generous limits: this benchmark is measuring gateway
    # overhead, not testing rate limiting (that's what the real-gateway
    # load test run already demonstrated).
    TEAM_CONFIGS["team-test"] = TeamConfig(
        team_id="team-test", requests_per_minute=1_000_000, burst_capacity=1_000_000, daily_budget_usd=1_000_000.0,
    )

    providers = {"instant": InstantProvider()}
    registry = ModelRegistry(providers)
    registry.register_tier("fast", primary=ModelTarget("instant", "model-a"))
    gateway.registry = registry


setup()

if __name__ == "__main__":
    print("Overhead benchmark server starting on http://localhost:8001")
    print("Real gateway code, fake instant provider — measures pure gateway overhead.")
    uvicorn.run(gateway.app, host="127.0.0.1", port=8001, log_level="warning")
