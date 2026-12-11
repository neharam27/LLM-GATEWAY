"""
Turns a ResilientStream into server-sent events. The events, in order:

  start   {request_id, provider, model, requested_tier, served_by_fallback}
  delta   {content}                        repeated, as text is generated
  done    same shape as the non-streaming response, minus `content`
  error   {detail}                         instead of `done`, if it breaks midway

Anything that fails before the first token is an ordinary HTTP error, not an
event: the status code is still ours to choose until the first byte is sent.
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Coroutine

from fastapi.responses import StreamingResponse

from app.core.resilience import ResilientStream
from app.core.schemas import ChatRequest, ChatResponse, ProviderError, Usage
from app.core.tracker import RequestTracker
from app.providers.base import LLMProvider

_background: set[asyncio.Task] = set()


def _run_detached(coro: Coroutine) -> asyncio.Task:
    """When a caller hangs up, the task serving them is cancelled and can't
    await anything more. Cleanup that must still happen runs on its own."""
    task = asyncio.create_task(coro)
    _background.add(task)  # asyncio only keeps weak references to tasks
    task.add_done_callback(_background.discard)
    return task


async def wait_for_background() -> None:
    while _background:
        await asyncio.gather(*_background, return_exceptions=True)


def _event(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(data)}\n\n"


def _estimate_tokens(characters: int) -> int:
    return -(-characters // 4)  # ~4 characters per token in English, rounded up


async def chat_events(
    request: ChatRequest, stream: ResilientStream, provider: LLMProvider, tracker: RequestTracker
) -> AsyncGenerator[str, None]:
    served = {
        "provider": stream.provider, "model": stream.model, "served_by_fallback": stream.served_by_fallback,
    }
    characters = 0

    def partial_usage() -> dict:
        # Real counts only come with the final chunk. A stream stopped early
        # still cost money, so estimate; otherwise hanging up just before
        # the end would be a way around the budget.
        in_tok = _estimate_tokens(sum(len(m.content) for m in request.messages))
        out_tok = _estimate_tokens(characters)
        return {
            "input_tokens": in_tok, "output_tokens": out_tok, "tokens_estimated": True,
            "cost_usd": provider.cost_of(stream.model, in_tok, out_tok),
        }

    chunks = stream.chunks()
    closed_out = False
    try:
        yield _event("start", {"request_id": tracker.id, "requested_tier": request.model, **served})
        final = None
        async for chunk in chunks:
            if chunk.content:
                characters += len(chunk.content)
                yield _event("delta", {"content": chunk.content})
            if chunk.finish_reason:
                final = chunk

        cost = provider.cost_of(stream.model, final.input_tokens, final.output_tokens)
        closed_out = True
        # Shielded: a caller hanging up right now must not lose the spend.
        await asyncio.shield(_run_detached(tracker.finish(
            "success", 200, **served, cost_usd=cost,
            input_tokens=final.input_tokens, output_tokens=final.output_tokens,
        )))
        yield _event("done", ChatResponse(
            id=tracker.id, request_id=tracker.id, requested_tier=request.model, content="",
            usage=Usage(input_tokens=final.input_tokens, output_tokens=final.output_tokens),
            latency_ms=tracker.record.latency_ms, cost_usd=cost, finish_reason=final.finish_reason, **served,
        ).model_dump(exclude={"content"}))
    except ProviderError as e:
        closed_out = True
        await asyncio.shield(_run_detached(
            tracker.finish("error", 502, **served, **partial_usage(), error=e.message)
        ))
        yield _event("error", {"detail": f"the response was interrupted: {e}"})
    finally:
        if not closed_out:
            _run_detached(tracker.finish(
                "cancelled", 499, **served, **partial_usage(), error="caller disconnected"
            ))
        _run_detached(chunks.aclose())  # stops generation upstream


class EventStreamResponse(StreamingResponse):
    def __init__(self, events: AsyncGenerator[str, None], headers: dict[str, str]):
        super().__init__(events, media_type="text/event-stream", headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # stops nginx holding events back
            **headers,
        })
        self._events = events

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            # On disconnect Starlette just drops the generator. Close it, so
            # its cleanup runs now and not whenever it is garbage-collected.
            _run_detached(self._events.aclose())
