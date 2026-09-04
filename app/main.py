"""
Minimal FastAPI entrypoint for the gateway. This is intentionally thin
right now — one endpoint, no rate limiting, no fallback logic yet. Its job
is to prove the provider abstraction from Phase 1 works end-to-end over
HTTP, before we start layering resilience and rate limiting on top of it
in later phases.
"""
from __future__ import annotations

import os

import time

import redis.asyncio as redis
from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import PlainTextResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app.core.budget import BudgetTracker
from app.core.circuit_breaker import CircuitBreakerRegistry
from app.core.metrics import (
    BUDGET_REJECTIONS,
    COST_TOTAL_USD,
    FALLBACK_SERVED_COUNT,
    RATE_LIMIT_REJECTIONS,
    REQUEST_COUNT,
    REQUEST_LATENCY_SECONDS,
    set_circuit_breaker_gauge,
)
from app.core.rate_limiter import TokenBucketRateLimiter
from app.core.registry import build_default_registry
from app.core.resilience import complete_with_resilience
from app.core.schemas import ChatRequest, ChatResponse, ProviderError
from app.core.teams import get_team_config
from app.providers.ollama_provider import OllamaProvider

app = FastAPI(title="LLM Gateway", version="0.4.0-phase4")

# --- Provider setup -----------------------------------------------------
# Ollama is always available (free, local). OpenAI is wired in only if an
# API key is present in the environment — this mirrors how you'd do
# optional-provider config in a real deployment.
providers = {"ollama": OllamaProvider(base_url=os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434"))}

if os.environ.get("OPENAI_API_KEY"):
    from app.providers.openai_provider import OpenAIProvider
    providers["openai"] = OpenAIProvider(api_key=os.environ["OPENAI_API_KEY"])

registry = build_default_registry(providers)

# --- Rate limiting / budget setup (Phase 2) ------------------------------
redis_client = redis.from_url(
    os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
    decode_responses=True,
)
rate_limiter = TokenBucketRateLimiter(redis_client)
budget_tracker = BudgetTracker(redis_client)

# --- Resilience setup (Phase 3) ------------------------------------------
# failure_threshold=3: open the circuit after 3 consecutive failures on a
# target. reset_timeout=20s: fairly short for local demo purposes — in
# production this is usually 30-60s so you don't flap during brief blips.
circuit_breakers = CircuitBreakerRegistry(failure_threshold=3, reset_timeout_seconds=20.0)


@app.get("/health")
async def health():
    """Basic liveness endpoint — not the same as provider health checks
    (that's Phase 3). This just confirms the gateway process itself is up."""
    return {"status": "ok"}


@app.get("/v1/models")
async def list_models():
    """List the logical tiers callers can request, and what they currently
    resolve to. Useful for debugging and for a future admin dashboard."""
    return {
        tier: {
            "primary": {"provider": cfg.primary.provider_name, "model": cfg.primary.model_id},
            "fallbacks": [
                {"provider": f.provider_name, "model": f.model_id} for f in cfg.fallbacks
            ],
        }
        for tier, cfg in registry.tiers.items()
    }


@app.get("/v1/circuit-breakers")
async def circuit_breaker_status():
    """
    Debug/ops endpoint: shows the current state (closed/open/half_open) of
    every provider+model target the gateway has attempted so far. In a real
    deployment this is exactly the kind of thing you'd feed into a Grafana
    panel (Phase 5) instead of checking by hand.
    """
    return circuit_breakers.snapshot()


@app.get("/metrics")
async def metrics():
    """
    Prometheus scrapes this endpoint on an interval (typically every 15s)
    to pull the current values of every metric defined in app/core/metrics.py.
    This is the ONE new endpoint that turns everything else in this file
    from 'stuff you'd have to check by hand' into 'stuff a dashboard shows
    automatically.'
    """
    return PlainTextResponse(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/v1/chat/completions", response_model=ChatResponse)
async def chat_completions(request: ChatRequest, response: Response):
    """
    Phase 4 adds metrics at every decision point in this function, so
    everything we've been checking manually with curl in Phases 2-3 (rate
    limit state, budget state, circuit breaker state, success/failure) now
    flows into Prometheus automatically.
    """
    team = get_team_config(request.team_id)
    start_time = time.perf_counter()

    # --- Gate 1: rate limit -------------------------------------------
    rl_result = await rate_limiter.check(
        team_id=team.team_id,
        capacity=team.burst_capacity,
        requests_per_minute=team.requests_per_minute,
    )
    if not rl_result.allowed:
        RATE_LIMIT_REJECTIONS.labels(team_id=team.team_id).inc()
        REQUEST_COUNT.labels(
            team_id=team.team_id, tier=request.model, provider="n/a", model="n/a", outcome="rate_limited"
        ).inc()
        # BUG FIX (found by Phase 6 integration tests): setting headers on
        # the injected `response` object here does NOT work — FastAPI's
        # exception handler builds a fresh response from HTTPException's
        # own `headers` param and silently discards anything set on the
        # route's `response` object once an exception is raised. Headers
        # for an error response MUST be passed directly to HTTPException.
        raise HTTPException(
            status_code=429,
            detail=f"rate limit exceeded for team '{team.team_id}'; retry after "
                    f"{rl_result.retry_after_seconds:.1f}s",
            headers={"Retry-After": str(round(rl_result.retry_after_seconds, 1))},
        )

    # --- Gate 2: budget --------------------------------------------------
    budget_status = await budget_tracker.check(team.team_id, team.daily_budget_usd)
    if budget_status.over_budget:
        BUDGET_REJECTIONS.labels(team_id=team.team_id).inc()
        REQUEST_COUNT.labels(
            team_id=team.team_id, tier=request.model, provider="n/a", model="n/a", outcome="budget_exceeded"
        ).inc()
        raise HTTPException(
            status_code=402,  # Payment Required — the semantically correct code here
            detail=f"team '{team.team_id}' has exceeded its daily budget "
                    f"(${budget_status.spent_usd:.4f} / ${budget_status.limit_usd:.2f})",
        )

    # --- Resolve tier and call through the resilience layer --------------
    try:
        tier_config = registry.get_tier(request.model)
    except KeyError as e:
        raise HTTPException(status_code=400, detail=str(e))

    try:
        result = await complete_with_resilience(request, tier_config, registry, circuit_breakers)
    except ProviderError as e:
        # Every target in the primary + fallback chain failed or was
        # circuit-open. This is now a genuine "the whole tier is down"
        # situation, not just "one provider hiccuped."
        REQUEST_COUNT.labels(
            team_id=team.team_id, tier=request.model,
            provider=tier_config.primary.provider_name, model=tier_config.primary.model_id,
            outcome="error",
        ).inc()
        _sync_circuit_breaker_gauges(tier_config)
        raise HTTPException(status_code=502, detail=f"all providers unavailable for tier "
                                                       f"'{request.model}': {e}")

    # --- Success: record everything -----------------------------------
    elapsed = time.perf_counter() - start_time
    REQUEST_COUNT.labels(
        team_id=team.team_id, tier=request.model, provider=result.provider, model=result.model, outcome="success"
    ).inc()
    REQUEST_LATENCY_SECONDS.labels(team_id=team.team_id, tier=request.model, provider=result.provider).observe(elapsed)
    if result.cost_usd > 0:
        COST_TOTAL_USD.labels(team_id=team.team_id, provider=result.provider, model=result.model).inc(result.cost_usd)
    if result.served_by_fallback:
        FALLBACK_SERVED_COUNT.labels(team_id=team.team_id, tier=request.model).inc()
    _sync_circuit_breaker_gauges(tier_config)

    # Record actual spend AFTER the call, since we only know real cost now.
    await budget_tracker.record_spend(team.team_id, result.cost_usd)

    # Surface rate limit headroom to the caller — standard practice so
    # well-behaved clients can self-throttle before hitting 429s.
    response.headers["X-RateLimit-Remaining"] = str(round(rl_result.tokens_remaining, 2))
    response.headers["X-Budget-Remaining-USD"] = f"{budget_status.remaining_usd - result.cost_usd:.4f}"

    return result


def _sync_circuit_breaker_gauges(tier_config) -> None:
    """After every request, push the current state of every target in this
    tier's chain into the Prometheus gauge, so Grafana always reflects the
    latest known state without needing a separate polling loop."""
    for target in [tier_config.primary, *tier_config.fallbacks]:
        breaker = circuit_breakers.get(target.provider_name, target.model_id)
        set_circuit_breaker_gauge(breaker.name, breaker.state.value)
