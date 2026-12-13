"""
OpenAI with Gemini as its backup: what the "best" tier does when either fails,
and what the two adapters send and bill. No network: HTTP is mocked.
"""
import asyncio
import functools
import json

import httpx
import pytest

from app.core.circuit_breaker import CircuitBreakerRegistry
from app.core.registry import build_default_registry
from app.core.resilience import complete_with_resilience, stream_with_resilience
from app.core.schemas import ChatRequest
from app.providers.gemini_provider import GeminiProvider
from app.providers.ollama_provider import OllamaProvider
from app.providers.openai_provider import OpenAIProvider

REQUEST = ChatRequest(model="best", team_id="t", max_tokens=50, messages=[{"role": "user", "content": "hi"}])
USAGE = {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1400}  # 300 thinking tokens


@pytest.fixture
def upstream(monkeypatch):
    real_client = httpx.AsyncClient
    calls: list[tuple[str, dict]] = []

    def install(**behaviour):
        def handler(request):
            host = request.url.host
            name = "openai" if "openai.com" in host else "gemini" if "googleapis" in host else "ollama"
            body = json.loads(request.content)
            calls.append((name, body))
            reply = behaviour[name]
            return reply(body) if callable(reply) else reply
        monkeypatch.setattr(
            httpx, "AsyncClient", functools.partial(real_client, transport=httpx.MockTransport(handler)))
        return calls
    return install


def answer(text):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}, "finish_reason": "stop"}], "usage": USAGE})


def local(text):
    return httpx.Response(200, json={"message": {"content": text}, "done_reason": "stop",
                                     "prompt_eval_count": 1, "eval_count": 1})


def chain(*cloud):
    adapters = {"openai": OpenAIProvider("k1"), "gemini": GeminiProvider("k2")}
    registry = build_default_registry({"ollama": OllamaProvider(), **{n: adapters[n] for n in cloud}})
    return registry, registry.get_tier("best")


def ask(registry, tier, request=REQUEST):
    return asyncio.run(complete_with_resilience(
        request, tier, registry, CircuitBreakerRegistry(), backoff_base_seconds=0))


@pytest.mark.parametrize("cloud, expected", [
    (("openai", "gemini"), ["openai/gpt-6-luna", "gemini/gemini-3.8-flash", "ollama/llama3.1:8b"]),
    (("openai",), ["openai/gpt-6-luna", "ollama/llama3.1:8b"]),
    (("gemini",), ["gemini/gemini-3.8-flash", "ollama/llama3.1:8b"]),
    ((), ["ollama/llama3.1:8b", "ollama/mistral:7b"]),
])
def test_best_tier_uses_whichever_keys_are_set(cloud, expected):
    _, tier = chain(*cloud)
    assert [f"{t.provider_name}/{t.model_id}" for t in (tier.primary, *tier.fallbacks)] == expected


def test_openai_answers_when_healthy_and_thinking_tokens_are_billed(upstream):
    calls = upstream(openai=answer("from openai"))
    result = ask(*chain("openai", "gemini"))
    assert (result.provider, result.content, result.served_by_fallback) == ("openai", "from openai", False)
    assert result.usage.output_tokens == 400  # total minus prompt, not just the 100 visible
    assert result.cost_usd == pytest.approx((1000 * 0.10 + 400 * 0.50) / 1_000_000)
    assert calls[0][1]["max_completion_tokens"] == 50


@pytest.mark.parametrize("status", [401, 429, 500])
def test_gemini_takes_over_when_openai_fails(upstream, status):
    calls = upstream(openai=httpx.Response(status, text="nope"), gemini=answer("from gemini"))
    result = ask(*chain("openai", "gemini"))
    assert (result.provider, result.content, result.served_by_fallback) == ("gemini", "from gemini", True)
    assert result.cost_usd == pytest.approx((1000 * 1.50 + 400 * 7.50) / 1_000_000)
    gemini_body = next(body for name, body in calls if name == "gemini")
    assert gemini_body["max_tokens"] == 50 and gemini_body["model"] == "gemini-3.8-flash"


def test_the_local_model_answers_when_both_clouds_are_down(upstream):
    upstream(openai=httpx.Response(500), gemini=httpx.Response(503), ollama=local("from llama"))
    result = ask(*chain("openai", "gemini"))
    assert (result.provider, result.content, result.cost_usd) == ("ollama", "from llama", 0.0)


def picky(body):
    """A model that accepts only the default temperature."""
    if "temperature" in body:
        return httpx.Response(400, json={"error": {"message": "Unsupported value: 'temperature'"}})
    if body.get("stream"):
        event = {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}
        usage = {"choices": [], "usage": USAGE}
        return httpx.Response(200, text=f"data: {json.dumps(event)}\n\ndata: {json.dumps(usage)}\n\ndata: [DONE]\n\n")
    return answer("ok")


def test_a_rejected_temperature_is_dropped_and_the_same_provider_answers(upstream):
    calls = upstream(openai=picky)
    result = ask(*chain("openai", "gemini"))
    assert (result.provider, result.content) == ("openai", "ok")
    assert ["temperature" in body for _, body in calls] == [True, False]


def test_streaming_drops_a_rejected_temperature_too(upstream):
    upstream(openai=picky)
    registry, tier = chain("openai", "gemini")

    async def run():
        stream = await stream_with_resilience(
            REQUEST.model_copy(update={"stream": True}), tier, registry, CircuitBreakerRegistry(), backoff_base_seconds=0)
        return stream.provider, [chunk async for chunk in stream.chunks()]

    provider, chunks = asyncio.run(run())
    assert provider == "openai"
    assert "".join(c.content for c in chunks) == "ok"
    assert chunks[-1].output_tokens == 400


def test_a_bad_gemini_key_counts_against_gemini_not_the_caller():
    error = GeminiProvider("k")._http_error(400, '{"message": "Please pass a valid API key"}')
    assert (error.status_code, error.caused_by_caller, error.retryable) == (401, False, False)
    assert GeminiProvider("k")._http_error(400, "messages must not be empty").caused_by_caller
