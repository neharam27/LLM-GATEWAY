"""
The resilience layer: this is what actually makes provider outages
invisible to callers. Given a tier's primary + fallback chain (from the
Phase 1 registry), it:

  1. Skips any target whose circuit breaker is OPEN (known-bad, in cooldown)
  2. Retries transient failures on the SAME target with exponential backoff
  3. Falls through to the next target in the chain if the current one is
     exhausted (retries used up, or non-retryable error, or circuit open)
  4. Updates each target's circuit breaker based on the outcome

Callers of complete_with_resilience() never see any of this — they get
back either a successful ChatResponse (possibly served_by_fallback=True)
or a ProviderError if every target in the chain failed.
"""
from __future__ import annotations

import asyncio
import logging

from app.core.circuit_breaker import CircuitBreakerRegistry
from app.core.registry import ModelRegistry, TierConfig
from app.core.schemas import ChatRequest, ChatResponse, ProviderError

logger = logging.getLogger("gateway.resilience")


async def complete_with_resilience(
    request: ChatRequest,
    tier_config: TierConfig,
    registry: ModelRegistry,
    breakers: CircuitBreakerRegistry,
    max_retries_per_target: int = 2,
    backoff_base_seconds: float = 0.5,
) -> ChatResponse:
    targets = [tier_config.primary, *tier_config.fallbacks]
    last_error: ProviderError | None = None

    for target_index, target in enumerate(targets):
        breaker = breakers.get(target.provider_name, target.model_id)

        if not breaker.allow_request():
            logger.warning(f"circuit open for {breaker.name}, skipping to next fallback")
            continue

        provider = registry.get_provider(target.provider_name)
        attempt = 0

        while attempt <= max_retries_per_target:
            try:
                response = await provider.complete(request, model_id=target.model_id)
                breaker.record_success()
                response.served_by_fallback = target_index > 0
                return response

            except ProviderError as e:
                last_error = e
                is_last_attempt = attempt == max_retries_per_target

                if not e.retryable or is_last_attempt:
                    # Either the error isn't worth retrying (e.g. a 400), or
                    # we've used up our retries on this target. Either way,
                    # this target is done — record the failure and move on
                    # to the next one in the fallback chain.
                    breaker.record_failure()
                    break

                # Retryable and attempts remain: back off, then try the
                # SAME target again. Exponential: 0.5s, 1s, 2s, ...
                delay = backoff_base_seconds * (2 ** attempt)
                logger.info(f"{breaker.name} failed (retryable), retrying in {delay}s "
                            f"(attempt {attempt + 1}/{max_retries_per_target})")
                await asyncio.sleep(delay)
                attempt += 1

    # Every target in the chain was either circuit-open or exhausted its retries.
    raise last_error or ProviderError(
        provider="gateway", message="no available targets for this tier", retryable=False
    )
