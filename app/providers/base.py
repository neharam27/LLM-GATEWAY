"""
The provider interface. This is the seam in the architecture: everything
above this line (rate limiting, fallback, observability) only ever talks
to this interface. Everything below it (Ollama, OpenAI, Anthropic specifics)
is swappable without touching the rest of the system.
"""
from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator
from dataclasses import dataclass

import httpx

from app.core.schemas import ChatRequest, ChatResponse, ProviderError, Usage


# Separate from the read timeout, so that waiting patiently for a slow model
# doesn't also mean waiting that long to notice an unreachable server.
CONNECT_TIMEOUT_SECONDS = 5.0


@dataclass
class StreamChunk:
    """One piece of a streamed completion. Text arrives in `content`; the
    last chunk sets `finish_reason` and carries the real token counts."""
    content: str = ""
    finish_reason: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0


class LLMProvider(ABC):
    """Base class every provider adapter implements."""

    name: str  # e.g. "ollama", "openai" — set by subclasses

    # Pricing per 1M tokens, in USD. Local models are $0 — that's part of
    # what makes them attractive fallback/cheap-tier targets.
    input_price_per_1m: float = 0.0
    output_price_per_1m: float = 0.0

    @abstractmethod
    async def _call(self, request: ChatRequest, model_id: str) -> tuple[str, int, int, str]:
        """
        Provider-specific implementation. Must return:
            (content, input_tokens, output_tokens, finish_reason)
        Should raise ProviderError on failure — see
        app.core.schemas.ProviderError. Anything else is converted by
        complete(), so an unforeseen failure still reaches the fallback chain.
        """
        raise NotImplementedError

    async def _stream(self, request: ChatRequest, model_id: str) -> AsyncGenerator[StreamChunk, None]:
        """Streaming counterpart of _call. Providers without native streaming
        inherit this version, which delivers the whole answer as one chunk."""
        content, in_tok, out_tok, finish_reason = await self._call(request, model_id)
        yield StreamChunk(content=content)
        yield StreamChunk(finish_reason=finish_reason, input_tokens=in_tok, output_tokens=out_tok)

    def prices_for(self, model_id: str) -> tuple[float, float]:
        """(input, output) USD per 1M tokens. Looked up per call and never
        stored on the instance: one provider object serves many concurrent
        requests for different models."""
        return self.input_price_per_1m, self.output_price_per_1m

    def cost_of(self, model_id: str, input_tokens: int, output_tokens: int) -> float:
        input_price, output_price = self.prices_for(model_id)
        return (input_tokens / 1_000_000) * input_price + (output_tokens / 1_000_000) * output_price

    async def complete(self, request: ChatRequest, model_id: str) -> ChatResponse:
        """
        Public entrypoint. Wraps _call with timing and cost calculation so
        every subclass gets these for free and can't forget to compute them
        (a common source of bugs when every provider does its own thing).
        """
        start = time.perf_counter()
        try:
            content, in_tok, out_tok, finish_reason = await self._call(request, model_id)
        except Exception as e:
            raise self._as_provider_error(e) from e
        latency_ms = (time.perf_counter() - start) * 1000

        return ChatResponse(
            id=f"{self.name}-{int(time.time() * 1000)}",
            provider=self.name,
            model=model_id,
            requested_tier=request.model,
            content=content,
            usage=Usage(input_tokens=in_tok, output_tokens=out_tok),
            latency_ms=latency_ms,
            cost_usd=self.cost_of(model_id, in_tok, out_tok),
            finish_reason=finish_reason,
        )

    async def stream(self, request: ChatRequest, model_id: str) -> AsyncGenerator[StreamChunk, None]:
        """Public streaming entrypoint, with the same error guarantee as
        complete(). A stream that ends without a finish_reason was cut off,
        and is reported as a failure rather than as a short answer."""
        finished = False
        inner = self._stream(request, model_id)
        try:
            async for chunk in inner:
                finished = finished or chunk.finish_reason is not None
                yield chunk
        except Exception as e:
            raise self._as_provider_error(e) from e
        finally:
            await inner.aclose()  # releases the upstream connection promptly
        if not finished:
            raise ProviderError(self.name, "stream ended before the response was complete", retryable=True)

    def _as_provider_error(self, e: Exception) -> ProviderError:
        if isinstance(e, ProviderError):
            return e
        if isinstance(e, httpx.TimeoutException):
            return ProviderError(self.name, f"timed out ({type(e).__name__})", retryable=True, timed_out=True)
        if isinstance(e, httpx.HTTPError):
            # Connection refused, dropped mid-response, protocol errors, ...
            return ProviderError(self.name, f"connection failed: {e or type(e).__name__}", retryable=True)
        # Typically a 200 whose body isn't the shape we expect.
        return ProviderError(self.name, f"unexpected response ({type(e).__name__}: {e})", retryable=False)

    def _http_error(self, status_code: int, body: str) -> ProviderError:
        # 5xx and 429 are worth retrying/falling back on; 4xx (bad request)
        # generally isn't — retrying the same malformed request just fails again.
        return ProviderError(
            self.name, f"HTTP {status_code}: {body[:200]}",
            retryable=status_code >= 500 or status_code == 429, status_code=status_code,
        )

    @abstractmethod
    async def health_check(self) -> bool:
        """Lightweight liveness probe, used by app.core.health."""
        raise NotImplementedError
