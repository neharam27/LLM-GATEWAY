"""
The provider interface. This is the seam in the architecture: everything
above this line (rate limiting, fallback, observability) only ever talks
to this interface. Everything below it (Ollama, OpenAI, Anthropic specifics)
is swappable without touching the rest of the system.
"""
from __future__ import annotations

import time
from abc import ABC, abstractmethod

from app.core.schemas import ChatRequest, ChatResponse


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
        Must raise ProviderError (never a raw exception) on failure —
        see app.core.schemas.ProviderError.
        """
        raise NotImplementedError

    async def complete(self, request: ChatRequest, model_id: str) -> ChatResponse:
        """
        Public entrypoint. Wraps _call with timing and cost calculation so
        every subclass gets these for free and can't forget to compute them
        (a common source of bugs when every provider does its own thing).
        """
        start = time.perf_counter()
        content, in_tok, out_tok, finish_reason = await self._call(request, model_id)
        latency_ms = (time.perf_counter() - start) * 1000

        cost = (
            (in_tok / 1_000_000) * self.input_price_per_1m
            + (out_tok / 1_000_000) * self.output_price_per_1m
        )

        from app.core.schemas import Usage
        return ChatResponse(
            id=f"{self.name}-{int(time.time() * 1000)}",
            provider=self.name,
            model=model_id,
            requested_tier=request.model,
            content=content,
            usage=Usage(input_tokens=in_tok, output_tokens=out_tok),
            latency_ms=latency_ms,
            cost_usd=cost,
            finish_reason=finish_reason,
        )

    @abstractmethod
    async def health_check(self) -> bool:
        """Lightweight liveness probe used by Phase 3's health checker."""
        raise NotImplementedError
