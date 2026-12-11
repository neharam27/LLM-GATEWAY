"""
The resilience layer: this is what actually makes provider outages
invisible to callers. Given a tier's primary + fallback chain (from the
Phase 1 registry), it:

  1. Skips any target whose circuit breaker is OPEN (known-bad, in cooldown)
  2. Retries transient failures on the SAME target with exponential backoff
     (except timeouts: those already cost the caller a full timeout, so we
     go straight to the fallback instead of waiting again)
  3. Falls through to the next target in the chain if the current one is
     exhausted (retries used up, or non-retryable error, or circuit open)
  4. Updates each target's circuit breaker based on the outcome. Errors the
     caller caused (a 400) don't count: they say nothing about the target's
     health, and counting them would let one team's bad requests block a
     model for everyone
  5. Gives up once the overall deadline passes, however many targets remain

Callers never see any of this — they get back either a successful response
(possibly served_by_fallback=True) or a ProviderError if every target in
the chain failed. The `attempts` list records the path for the request log.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

from app.core.circuit_breaker import CircuitBreaker, CircuitBreakerRegistry
from app.core.outages import OutageSimulator
from app.core.registry import ModelRegistry, ModelTarget, TierConfig
from app.core.schemas import ChatRequest, ChatResponse, ProviderError
from app.providers.base import LLMProvider, StreamChunk

logger = logging.getLogger("gateway.resilience")

T = TypeVar("T")

DEFAULT_DEADLINE_SECONDS = 120.0


@dataclass
class Attempt:
    """One step on a request's path through the fallback chain."""
    provider: str
    model: str
    outcome: str                  # success | failed | skipped (circuit open)
    duration_ms: float = 0.0
    error: str | None = None


@dataclass
class _Served:
    """Which target answered, and the bookkeeping needed to close it out."""
    target: ModelTarget
    breaker: CircuitBreaker
    attempt: Attempt
    is_fallback: bool


async def _run_chain(
    tier_config: TierConfig,
    registry: ModelRegistry,
    breakers: CircuitBreakerRegistry,
    call: Callable[[LLMProvider, str], Awaitable[T]],
    attempts: list[Attempt],
    max_retries_per_target: int,
    backoff_base_seconds: float,
    deadline_seconds: float,
    outages: OutageSimulator | None = None,
) -> tuple[T, _Served]:
    """Walk the chain until `call` succeeds on some target. The caller is
    responsible for breaker.record_success(), because for a stream "the
    first token arrived" isn't success yet."""
    deadline = time.monotonic() + deadline_seconds
    last_error: ProviderError | None = None

    for target_index, target in enumerate([tier_config.primary, *tier_config.fallbacks]):
        breaker = breakers.get(target.provider_name, target.model_id)

        if not breaker.allow_request():
            logger.warning(f"circuit open for {breaker.name}, skipping to next fallback")
            attempts.append(Attempt(target.provider_name, target.model_id, "skipped", error="circuit open"))
            continue

        provider = registry.get_provider(target.provider_name)

        for retry in range(max_retries_per_target + 1):
            started = time.monotonic()
            deadline_hit = False
            try:
                async with asyncio.timeout(max(0.0, deadline - started)):
                    if outages is not None:
                        outages.check(target.provider_name, target.model_id)
                    result = await call(provider, target.model_id)
            except ProviderError as e:
                error = e
            except TimeoutError:
                deadline_hit = True
                error = ProviderError(
                    target.provider_name, f"no response within the {deadline_seconds:g}s request deadline",
                    retryable=False, status_code=504, timed_out=True,
                )
            else:
                attempt = Attempt(
                    target.provider_name, target.model_id, "success", (time.monotonic() - started) * 1000
                )
                attempts.append(attempt)
                return result, _Served(target, breaker, attempt, is_fallback=target_index > 0)

            last_error = error
            attempts.append(Attempt(
                target.provider_name, target.model_id, "failed",
                (time.monotonic() - started) * 1000, error.message,
            ))

            delay = backoff_base_seconds * (2 ** retry)  # 0.5s, 1s, 2s, ...
            can_retry = (
                error.retryable
                and not error.timed_out
                and retry < max_retries_per_target
                and time.monotonic() + delay < deadline
            )
            if can_retry:
                logger.info(f"{breaker.name} failed (retryable), retrying in {delay}s "
                            f"(attempt {retry + 1}/{max_retries_per_target})")
                await asyncio.sleep(delay)
                continue

            # This target is done: record it, then move to the next fallback.
            if not error.caused_by_caller:
                breaker.record_failure(error.message)
            if deadline_hit:
                raise error
            break

    # Every target in the chain was either circuit-open or exhausted its retries.
    raise last_error or ProviderError(
        provider="gateway", message="every target's circuit breaker is open", retryable=False
    )


async def complete_with_resilience(
    request: ChatRequest,
    tier_config: TierConfig,
    registry: ModelRegistry,
    breakers: CircuitBreakerRegistry,
    max_retries_per_target: int = 2,
    backoff_base_seconds: float = 0.5,
    deadline_seconds: float = DEFAULT_DEADLINE_SECONDS,
    attempts: list[Attempt] | None = None,
    outages: OutageSimulator | None = None,
) -> ChatResponse:
    response, served = await _run_chain(
        tier_config, registry, breakers,
        lambda provider, model_id: provider.complete(request, model_id=model_id),
        attempts if attempts is not None else [],
        max_retries_per_target, backoff_base_seconds, deadline_seconds, outages,
    )
    served.breaker.record_success()
    response.served_by_fallback = served.is_fallback
    return response


class ResilientStream:
    """A stream that has already produced its first chunk, so the target
    serving it is settled. Iterate chunks() for the content."""

    def __init__(self, served: _Served, first: StreamChunk, rest: AsyncGenerator[StreamChunk, None]):
        self.provider = served.target.provider_name
        self.model = served.target.model_id
        self.served_by_fallback = served.is_fallback
        self._served = served
        self._first = first
        self._rest = rest

    async def chunks(self) -> AsyncGenerator[StreamChunk, None]:
        try:
            yield self._first
            async for chunk in self._rest:
                yield chunk
            self._served.breaker.record_success()
        except ProviderError as e:
            # Text has already reached the caller, so switching to another
            # model now would splice two different answers together. Fail
            # visibly instead, and let the breaker know.
            self._served.breaker.record_failure(e.message)
            self._served.attempt.outcome = "failed"
            self._served.attempt.error = e.message
            raise
        finally:
            await self._rest.aclose()


async def stream_with_resilience(
    request: ChatRequest,
    tier_config: TierConfig,
    registry: ModelRegistry,
    breakers: CircuitBreakerRegistry,
    max_retries_per_target: int = 2,
    backoff_base_seconds: float = 0.5,
    deadline_seconds: float = DEFAULT_DEADLINE_SECONDS,
    attempts: list[Attempt] | None = None,
    outages: OutageSimulator | None = None,
) -> ResilientStream:
    """Retries and fallback apply until the first chunk arrives. The deadline
    covers that wait too; afterwards the provider's own read timeout applies
    between chunks, so a long answer isn't cut off for being long."""

    async def open_stream(provider: LLMProvider, model_id: str):
        chunks = provider.stream(request, model_id)
        # Some providers open with empty chunks. Wait for real output, since
        # until then we can still fall back without the caller noticing.
        while True:
            chunk = await anext(chunks)
            if chunk.content or chunk.finish_reason:
                return chunk, chunks

    (first, rest), served = await _run_chain(
        tier_config, registry, breakers, open_stream,
        attempts if attempts is not None else [],
        max_retries_per_target, backoff_base_seconds, deadline_seconds, outages,
    )
    return ResilientStream(served, first, rest)
