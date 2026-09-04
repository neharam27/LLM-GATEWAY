"""
Integration tests: unlike Phases 1-4's unit tests (which tested each piece
in isolation with mocks), these exercise the REAL, fully wired FastAPI app
— rate limiter, budget tracker, resilience layer, and metrics all working
together — through actual HTTP requests via FastAPI's TestClient.

The only thing swapped out is the true external I/O boundary: real Redis
becomes fakeredis (so these tests run anywhere, no Docker required), and
the real Ollama/OpenAI network calls become a ScriptedProvider we control
directly. Everything else — the actual endpoint code, the actual rate
limiter Lua script, the actual circuit breaker state machine, the actual
resilience retry/fallback orchestration — is the real production code.

This is the same principle a real team applies in CI: you can't have your
test suite depend on a live LLM provider (flaky, slow, costs money), but
you also don't want to mock so much that the test stops proving anything
about how the pieces work TOGETHER.
"""
import fakeredis.aioredis
from fastapi.testclient import TestClient

import app.main as gateway
from app.core.budget import BudgetTracker
from app.core.circuit_breaker import CircuitBreakerRegistry
from app.core.rate_limiter import TokenBucketRateLimiter
from app.core.registry import ModelRegistry, ModelTarget
from app.core.teams import TEAM_CONFIGS, TeamConfig
from app.providers.base import LLMProvider
from app.core.schemas import ProviderError


class ScriptedProvider(LLMProvider):
    """Same pattern as Phase 3's resilience tests: a fake provider whose
    success/failure behavior is scripted per-call, so tests are deterministic."""

    def __init__(self, name: str, script: list[bool]):
        self.name = name
        self.script = script
        self.call_count = 0
        self.input_price_per_1m = 0.0
        self.output_price_per_1m = 0.0

    async def _call(self, request, model_id):
        outcome = self.script[min(self.call_count, len(self.script) - 1)]
        self.call_count += 1
        if outcome:
            return "integration test response", 10, 5, "stop"
        raise ProviderError(self.name, "scripted failure", retryable=False)

    async def health_check(self) -> bool:
        return True


def _reset_gateway_state(script: list[bool] = None, fallback_script: list[bool] = None):
    """
    Reassigns the module-level globals in app.main to fresh, isolated,
    fake versions before each test. This works because chat_completions()
    looks up these names from the module's globals at CALL time, not at
    import time — so swapping them here is enough to redirect the real
    endpoint code at fakes, with zero changes to main.py itself.
    """
    fake_redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    gateway.rate_limiter = TokenBucketRateLimiter(fake_redis)
    gateway.budget_tracker = BudgetTracker(fake_redis)
    gateway.circuit_breakers = CircuitBreakerRegistry(failure_threshold=1, reset_timeout_seconds=5.0)

    primary = ScriptedProvider("test-provider", script or [True])
    providers = {"test-provider": primary}
    registry = ModelRegistry(providers)

    if fallback_script is not None:
        fallback = ScriptedProvider("test-provider-fallback", fallback_script)
        providers["test-provider-fallback"] = fallback
        registry.providers = providers
        registry.register_tier(
            "fast",
            primary=ModelTarget("test-provider", "model-a"),
            fallbacks=[ModelTarget("test-provider-fallback", "model-b")],
        )
    else:
        registry.register_tier("fast", primary=ModelTarget("test-provider", "model-a"))

    gateway.registry = registry
    return fake_redis


def make_client() -> TestClient:
    return TestClient(gateway.app)


def test_full_success_flow_end_to_end():
    _reset_gateway_state(script=[True])
    client = make_client()

    resp = client.post("/v1/chat/completions", json={
        "model": "fast", "team_id": "team-test",
        "messages": [{"role": "user", "content": "hi"}],
    })

    assert resp.status_code == 200
    body = resp.json()
    assert body["content"] == "integration test response"
    assert body["served_by_fallback"] is False
    # Confirms the rate limiter and budget tracker ran and attached real headers.
    assert "X-RateLimit-Remaining" in resp.headers
    assert "X-Budget-Remaining-USD" in resp.headers


def test_rate_limit_enforced_through_real_http():
    _reset_gateway_state(script=[True, True, True, True, True])
    TEAM_CONFIGS["team-integration-ratelimit"] = TeamConfig(
        team_id="team-integration-ratelimit", requests_per_minute=1, burst_capacity=1, daily_budget_usd=10.0,
    )
    client = make_client()

    body = {"model": "fast", "team_id": "team-integration-ratelimit", "messages": [{"role": "user", "content": "hi"}]}

    first = client.post("/v1/chat/completions", json=body)
    assert first.status_code == 200

    second = client.post("/v1/chat/completions", json=body)
    assert second.status_code == 429
    assert "Retry-After" in second.headers

    del TEAM_CONFIGS["team-integration-ratelimit"]


def test_budget_exceeded_through_real_http():
    fake_redis = _reset_gateway_state(script=[True])
    TEAM_CONFIGS["team-integration-budget"] = TeamConfig(
        team_id="team-integration-budget", requests_per_minute=100, burst_capacity=100, daily_budget_usd=1.00,
    )
    client = make_client()

    import asyncio
    asyncio.run(gateway.budget_tracker.record_spend("team-integration-budget", 2.00))

    resp = client.post("/v1/chat/completions", json={
        "model": "fast", "team_id": "team-integration-budget",
        "messages": [{"role": "user", "content": "hi"}],
    })

    assert resp.status_code == 402
    assert "exceeded its daily budget" in resp.json()["detail"]

    del TEAM_CONFIGS["team-integration-budget"]


def test_fallback_through_real_http():
    # Primary always fails (non-retryable), fallback always succeeds.
    _reset_gateway_state(script=[False], fallback_script=[True])
    client = make_client()

    resp = client.post("/v1/chat/completions", json={
        "model": "fast", "team_id": "team-test",
        "messages": [{"role": "user", "content": "hi"}],
    })

    assert resp.status_code == 200
    body = resp.json()
    assert body["served_by_fallback"] is True
    assert body["provider"] == "test-provider-fallback"

    # And the circuit-breakers endpoint should reflect the primary's failure.
    cb_resp = client.get("/v1/circuit-breakers")
    assert cb_resp.json()["test-provider:model-a"] == "open"


def test_total_outage_returns_502():
    # Both primary and fallback fail — nothing left to serve the request.
    _reset_gateway_state(script=[False], fallback_script=[False])
    client = make_client()

    resp = client.post("/v1/chat/completions", json={
        "model": "fast", "team_id": "team-test",
        "messages": [{"role": "user", "content": "hi"}],
    })

    assert resp.status_code == 502
    assert "all providers unavailable" in resp.json()["detail"]


def test_metrics_endpoint_reflects_real_traffic():
    _reset_gateway_state(script=[True])
    client = make_client()

    client.post("/v1/chat/completions", json={
        "model": "fast", "team_id": "team-test",
        "messages": [{"role": "user", "content": "hi"}],
    })

    metrics_resp = client.get("/metrics")
    assert metrics_resp.status_code == 200
    assert "gateway_requests_total" in metrics_resp.text
    assert 'team_id="team-test"' in metrics_resp.text


def test_unknown_tier_returns_400():
    _reset_gateway_state(script=[True])
    client = make_client()

    resp = client.post("/v1/chat/completions", json={
        "model": "does-not-exist", "team_id": "team-test",
        "messages": [{"role": "user", "content": "hi"}],
    })

    assert resp.status_code == 400


if __name__ == "__main__":
    test_full_success_flow_end_to_end()
    test_rate_limit_enforced_through_real_http()
    test_budget_exceeded_through_real_http()
    test_fallback_through_real_http()
    test_total_outage_returns_502()
    test_metrics_endpoint_reflects_real_traffic()
    test_unknown_tier_returns_400()
    print("All Phase 6 integration tests passed.")
