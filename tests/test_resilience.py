"""
Tests complete_with_resilience end-to-end using fake providers whose
failure behavior we control directly — no real network, no real Ollama,
fully deterministic. This is the test that actually proves "the gateway
survives a provider outage," which is the headline claim of this project.
"""
import asyncio

from app.core.circuit_breaker import CircuitBreakerRegistry, CircuitState
from app.core.registry import ModelRegistry, ModelTarget, TierConfig
from app.core.resilience import complete_with_resilience
from app.core.schemas import ChatMessage, ChatRequest, ProviderError, Role
from app.providers.base import LLMProvider


class ScriptedProvider(LLMProvider):
    """A fake provider whose behavior is scripted call-by-call: e.g.
    [False, False, True] means "fail, fail, then succeed." Lets us test
    retry counts, fallback triggers, and circuit breaker trips precisely."""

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
            return "ok response", 10, 5, "stop"
        raise ProviderError(self.name, "simulated failure", retryable=True)

    async def health_check(self) -> bool:
        return True


def make_request() -> ChatRequest:
    return ChatRequest(model="fast", messages=[ChatMessage(role=Role.user, content="hi")], team_id="t")


def test_succeeds_on_primary_with_no_retries_needed():
    async def run():
        primary = ScriptedProvider("primary", [True])
        providers = {"primary": primary}
        registry = ModelRegistry(providers)
        registry.register_tier("fast", primary=ModelTarget("primary", "model-a"))
        breakers = CircuitBreakerRegistry(failure_threshold=3, reset_timeout_seconds=10)

        resp = await complete_with_resilience(make_request(), registry.get_tier("fast"), registry, breakers)
        assert resp.served_by_fallback is False
        assert primary.call_count == 1

    asyncio.run(run())


def test_retries_same_target_before_giving_up():
    async def run():
        # Fails twice, succeeds on the 3rd call — should recover via retry
        # WITHOUT ever needing to fall back to another target.
        primary = ScriptedProvider("primary", [False, False, True])
        providers = {"primary": primary}
        registry = ModelRegistry(providers)
        registry.register_tier("fast", primary=ModelTarget("primary", "model-a"))
        breakers = CircuitBreakerRegistry(failure_threshold=10, reset_timeout_seconds=10)

        resp = await complete_with_resilience(
            make_request(), registry.get_tier("fast"), registry, breakers,
            max_retries_per_target=2, backoff_base_seconds=0.01,  # fast for tests
        )
        assert resp.served_by_fallback is False
        assert primary.call_count == 3

    asyncio.run(run())


def test_falls_back_when_primary_exhausts_retries():
    async def run():
        primary = ScriptedProvider("primary", [False, False, False])  # always fails
        fallback = ScriptedProvider("fallback", [True])                # succeeds immediately
        providers = {"primary": primary, "fallback": fallback}
        registry = ModelRegistry(providers)
        registry.register_tier(
            "fast",
            primary=ModelTarget("primary", "model-a"),
            fallbacks=[ModelTarget("fallback", "model-b")],
        )
        breakers = CircuitBreakerRegistry(failure_threshold=10, reset_timeout_seconds=10)

        resp = await complete_with_resilience(
            make_request(), registry.get_tier("fast"), registry, breakers,
            max_retries_per_target=2, backoff_base_seconds=0.01,
        )
        assert resp.served_by_fallback is True, "should be marked as served by fallback"
        assert resp.provider == "fallback"
        assert primary.call_count == 3  # 1 initial + 2 retries, all failed
        assert fallback.call_count == 1

    asyncio.run(run())


def test_circuit_breaker_skips_known_bad_target_without_calling_it():
    async def run():
        primary = ScriptedProvider("primary", [False])
        fallback = ScriptedProvider("fallback", [True])
        providers = {"primary": primary, "fallback": fallback}
        registry = ModelRegistry(providers)
        registry.register_tier(
            "fast",
            primary=ModelTarget("primary", "model-a"),
            fallbacks=[ModelTarget("fallback", "model-b")],
        )
        # threshold=1: a single failure trips the breaker immediately.
        breakers = CircuitBreakerRegistry(failure_threshold=1, reset_timeout_seconds=30)

        # First request: primary fails once (no retries configured), trips
        # its breaker, falls back successfully.
        resp1 = await complete_with_resilience(
            make_request(), registry.get_tier("fast"), registry, breakers,
            max_retries_per_target=0, backoff_base_seconds=0.01,
        )
        assert resp1.provider == "fallback"
        assert breakers.get("primary", "model-a").state == CircuitState.open

        # Second request: primary's circuit is now OPEN. It should be
        # skipped entirely — call_count should NOT increase.
        calls_before = primary.call_count
        resp2 = await complete_with_resilience(
            make_request(), registry.get_tier("fast"), registry, breakers,
            max_retries_per_target=0, backoff_base_seconds=0.01,
        )
        assert primary.call_count == calls_before, "circuit-open target should be skipped, not called"
        assert resp2.provider == "fallback"

    asyncio.run(run())


def test_raises_when_all_targets_exhausted():
    async def run():
        primary = ScriptedProvider("primary", [False])
        fallback = ScriptedProvider("fallback", [False])
        providers = {"primary": primary, "fallback": fallback}
        registry = ModelRegistry(providers)
        registry.register_tier(
            "fast",
            primary=ModelTarget("primary", "model-a"),
            fallbacks=[ModelTarget("fallback", "model-b")],
        )
        breakers = CircuitBreakerRegistry(failure_threshold=10, reset_timeout_seconds=30)

        try:
            await complete_with_resilience(
                make_request(), registry.get_tier("fast"), registry, breakers,
                max_retries_per_target=0, backoff_base_seconds=0.01,
            )
            assert False, "expected ProviderError when every target fails"
        except ProviderError:
            pass

    asyncio.run(run())


if __name__ == "__main__":
    test_succeeds_on_primary_with_no_retries_needed()
    test_retries_same_target_before_giving_up()
    test_falls_back_when_primary_exhausts_retries()
    test_circuit_breaker_skips_known_bad_target_without_calling_it()
    test_raises_when_all_targets_exhausted()
    print("All Phase 3 resilience integration tests passed.")
