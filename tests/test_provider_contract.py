"""
Tests the provider abstraction contract itself — cost calc, timing,
response shape — using a fake in-memory provider. No network, no Ollama
needed. This is the kind of test that should run in CI on every commit.
"""
import asyncio

from app.core.schemas import ChatMessage, ChatRequest, ProviderError, Role
from app.providers.base import LLMProvider


class FakeProvider(LLMProvider):
    """A provider that returns canned responses — for testing the base
    class logic (cost calc, latency timing) in isolation."""
    name = "fake"
    input_price_per_1m = 1.0
    output_price_per_1m = 2.0

    def __init__(self, should_fail: bool = False):
        self.should_fail = should_fail

    async def _call(self, request, model_id):
        if self.should_fail:
            raise ProviderError(self.name, "simulated failure", retryable=True)
        await asyncio.sleep(0.01)
        return "Hello, world!", 100, 50, "stop"

    async def health_check(self) -> bool:
        return not self.should_fail


def make_request() -> ChatRequest:
    return ChatRequest(
        model="fast",
        messages=[ChatMessage(role=Role.user, content="hi")],
        team_id="team-test",
    )


def test_successful_completion_computes_cost_and_latency():
    provider = FakeProvider()
    resp = asyncio.run(provider.complete(make_request(), model_id="fake-model-v1"))

    assert resp.content == "Hello, world!"
    assert resp.usage.input_tokens == 100
    assert resp.usage.output_tokens == 50
    assert resp.usage.total_tokens == 150
    # cost = (100/1e6)*1.0 + (50/1e6)*2.0 = 0.0001 + 0.0001 = 0.0002
    assert abs(resp.cost_usd - 0.0002) < 1e-9
    assert resp.latency_ms > 0
    assert resp.provider == "fake"
    assert resp.model == "fake-model-v1"
    assert resp.served_by_fallback is False


def test_failure_raises_provider_error_with_retryable_flag():
    provider = FakeProvider(should_fail=True)
    try:
        asyncio.run(provider.complete(make_request(), model_id="fake-model-v1"))
        assert False, "expected ProviderError"
    except ProviderError as e:
        assert e.provider == "fake"
        assert e.retryable is True


if __name__ == "__main__":
    test_successful_completion_computes_cost_and_latency()
    test_failure_raises_provider_error_with_retryable_flag()
    print("All Phase 1 contract tests passed.")
