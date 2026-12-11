"""
Tests the real Ollama/OpenAI adapters against canned HTTP responses: what
they make of good answers, cut-off answers, and every way a call can break.
"""
import asyncio
import functools
import json

import httpx
import pytest

from app.core.schemas import ChatRequest, ProviderError
from app.providers.ollama_provider import OllamaProvider
from app.providers.openai_provider import OpenAIProvider

REQUEST = ChatRequest(model="fast", team_id="t", messages=[{"role": "user", "content": "hi"}])


@pytest.fixture
def upstream(monkeypatch):
    """Route the adapters' HTTP calls to a handler function."""
    real_client = httpx.AsyncClient

    def install(handler):
        monkeypatch.setattr(
            httpx, "AsyncClient", functools.partial(real_client, transport=httpx.MockTransport(handler)))
    return install


async def collect(stream):
    return [chunk async for chunk in stream]


def ndjson(*objects):
    return "\n".join(json.dumps(o) for o in objects)


def sse(*objects, done=True):
    return "".join(f"data: {json.dumps(o)}\n\n" for o in objects) + ("data: [DONE]\n\n" if done else "")


@pytest.mark.parametrize("provider", [OllamaProvider(), OpenAIProvider("k")], ids=lambda p: p.name)
@pytest.mark.parametrize("error, retryable, timed_out", [
    (httpx.ConnectError("refused"), True, False),
    (httpx.RemoteProtocolError("server disconnected"), True, False),
    (httpx.ReadError("reset"), True, False),
    (httpx.ReadTimeout("slow"), True, True),
])
def test_network_failures_become_provider_errors(upstream, provider, error, retryable, timed_out):
    def handler(request):
        raise error
    upstream(handler)

    for call in (lambda: provider.complete(REQUEST, "m"), lambda: collect(provider.stream(REQUEST, "m"))):
        with pytest.raises(ProviderError) as e:
            asyncio.run(call())
        assert (e.value.retryable, e.value.timed_out) == (retryable, timed_out)


@pytest.mark.parametrize("provider", [OllamaProvider(), OpenAIProvider("k")], ids=lambda p: p.name)
@pytest.mark.parametrize("body", ["<html>proxy page</html>", "{}"])
def test_unexpected_200_body_becomes_provider_error(upstream, provider, body):
    upstream(lambda request: httpx.Response(200, text=body))
    with pytest.raises(ProviderError):
        asyncio.run(provider.complete(REQUEST, "m"))


@pytest.mark.parametrize("status, by_caller", [(400, True), (422, True), (401, False), (404, False), (500, False)])
def test_only_request_errors_are_blamed_on_the_caller(upstream, status, by_caller):
    upstream(lambda request: httpx.Response(status, text="nope"))
    with pytest.raises(ProviderError) as e:
        asyncio.run(OllamaProvider().complete(REQUEST, "m"))
    assert e.value.caused_by_caller is by_caller


def test_concurrent_openai_calls_are_each_billed_at_their_own_price(upstream):
    async def handler(request):
        # The expensive call finishes last, after the cheap one has started.
        await asyncio.sleep(0.05 if json.loads(request.content)["model"] == "gpt-4o" else 0.01)
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "x"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1_000_000, "completion_tokens": 0},
        })
    upstream(handler)
    provider = OpenAIProvider("k")

    async def run():
        return await asyncio.gather(provider.complete(REQUEST, "gpt-4o"), provider.complete(REQUEST, "gpt-4o-mini"))

    expensive, cheap = asyncio.run(run())
    assert expensive.cost_usd == pytest.approx(2.50)
    assert cheap.cost_usd == pytest.approx(0.15)


def test_ollama_reports_truncated_answers(upstream):
    upstream(lambda request: httpx.Response(200, json={
        "message": {"content": "cut off mid"}, "done": True, "done_reason": "length"}))
    assert asyncio.run(OllamaProvider().complete(REQUEST, "m")).finish_reason == "length"


def test_ollama_stream(upstream):
    upstream(lambda request: httpx.Response(200, text=ndjson(
        {"message": {"content": "Hel"}, "done": False},
        {"message": {"content": "lo"}, "done": False},
        {"message": {"content": ""}, "done": True, "done_reason": "stop", "prompt_eval_count": 7, "eval_count": 2},
    )))
    chunks = asyncio.run(collect(OllamaProvider().stream(REQUEST, "m")))
    assert "".join(c.content for c in chunks) == "Hello"
    assert (chunks[-1].finish_reason, chunks[-1].input_tokens, chunks[-1].output_tokens) == ("stop", 7, 2)


def test_openai_stream_asks_for_and_reads_usage(upstream):
    def handler(request):
        assert json.loads(request.content)["stream_options"] == {"include_usage": True}
        return httpx.Response(200, text=sse(
            {"choices": [{"delta": {"role": "assistant"}}], "usage": None},
            {"choices": [{"delta": {"content": "Hel"}}]},
            {"choices": [{"delta": {"content": "lo"}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            {"choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": 2}},
        ))
    upstream(handler)
    chunks = asyncio.run(collect(OpenAIProvider("k").stream(REQUEST, "gpt-4o")))
    assert "".join(c.content for c in chunks) == "Hello"
    assert (chunks[-1].finish_reason, chunks[-1].input_tokens, chunks[-1].output_tokens) == ("stop", 7, 2)


@pytest.mark.parametrize("provider, body", [
    (OllamaProvider(), ndjson({"message": {"content": "Hel"}, "done": False})),
    (OllamaProvider(), ndjson({"message": {"content": "Hel"}}, {"error": "out of memory"})),
    (OpenAIProvider("k"), sse({"choices": [{"delta": {"content": "Hel"}}]}, done=False)),
], ids=["ollama-cut-off", "ollama-in-band-error", "openai-cut-off"])
def test_interrupted_stream_is_an_error_not_a_short_answer(upstream, provider, body):
    upstream(lambda request: httpx.Response(200, text=body))
    with pytest.raises(ProviderError):
        asyncio.run(collect(provider.stream(REQUEST, "m")))
