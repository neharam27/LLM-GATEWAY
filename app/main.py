"""
The gateway's HTTP layer. Endpoints stay thin: each one authenticates, calls
into app/core, and shapes the result. The module-level globals below are the
wiring, and tests swap them for fakes.

  POST /v1/chat/completions            the gateway itself
  GET  /v1/me                          who does this API key belong to?
  GET  /v1/models, /v1/providers, /v1/circuit-breakers
  GET  /v1/requests[/{id}], /v1/stats  history and dashboards
  *    /v1/teams..., /v1/keys/{id}     limits and API keys
  GET  /health, /metrics               for machines; no API key needed
"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path as FilePath
from typing import Annotated, Literal

import redis.asyncio as redis
from fastapi import Depends, FastAPI, HTTPException, Path, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field
from redis.exceptions import RedisError

from app.core.auth import Principal, authenticate, validate_admin_key
from app.core.budget import BudgetTracker
from app.core.circuit_breaker import CircuitBreakerRegistry
from app.core.frontend import mount_frontend
from app.core.health import HealthMonitor
from app.core.metrics import set_circuit_breaker_gauge
from app.core.outages import MAX_DURATION_SECONDS, OutageSimulator
from app.core.rate_limiter import TokenBucketRateLimiter
from app.core.registry import build_default_registry
from app.core.resilience import DEFAULT_DEADLINE_SECONDS, complete_with_resilience, stream_with_resilience
from app.core.schemas import TEAM_ID_PATTERN, ChatRequest, ChatResponse, ProviderError
from app.core.store import WINDOWS, Store
from app.core.streaming import EventStreamResponse, chat_events, wait_for_background
from app.core.teams import TEAM_CONFIGS, TeamConfig, get_team_config
from app.core.tracker import RequestTracker
from app.providers import gemini_provider, openai_provider
from app.providers.ollama_provider import OllamaProvider

logger = logging.getLogger("gateway")

# --- Provider setup -----------------------------------------------------
# Ollama is always available (free, local). OpenAI and Gemini are wired in only
# if their API keys are present in the environment — this mirrors how you'd do
# optional-provider config in a real deployment.
#
# The timeout is how long a provider may go silent. Ollama needs far more than
# a hosted API: after a few idle minutes it unloads the model, and the next
# request waits while several GB are read back from disk.
OLLAMA_TIMEOUT_SECONDS = float(os.environ.get("OLLAMA_TIMEOUT_SECONDS", 90))
CLOUD_TIMEOUT_SECONDS = float(os.environ.get("OPENAI_TIMEOUT_SECONDS", 30))
REQUEST_DEADLINE_SECONDS = float(os.environ.get("REQUEST_DEADLINE_SECONDS", DEFAULT_DEADLINE_SECONDS))

providers = {"ollama": OllamaProvider(
    base_url=os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434"), timeout=OLLAMA_TIMEOUT_SECONDS,
)}

# Cloud providers for the "best" tier: OpenAI first, Gemini as its backup.
# Each is used only if its API key is set.
OPENAI_MODEL = os.environ.get("OPENAI_MODEL") or openai_provider.DEFAULT_MODEL
GEMINI_MODEL = os.environ.get("GEMINI_MODEL") or gemini_provider.DEFAULT_MODEL
for key_variable, adapter, model, pricing in (
    ("OPENAI_API_KEY", openai_provider.OpenAIProvider, OPENAI_MODEL, openai_provider.PRICING),
    ("GEMINI_API_KEY", gemini_provider.GeminiProvider, GEMINI_MODEL, gemini_provider.PRICING),
):
    if os.environ.get(key_variable):
        if model not in pricing:
            raise RuntimeError(f"no price listed for model '{model}', so budgets could not be enforced. "
                               f"Known models: {', '.join(pricing)}")
        providers[adapter.name] = adapter(api_key=os.environ[key_variable], timeout=CLOUD_TIMEOUT_SECONDS)

registry = build_default_registry(providers, openai_model=OPENAI_MODEL, gemini_model=GEMINI_MODEL)

# --- Rate limiting / budget setup (Phase 2) ------------------------------
redis_client = redis.from_url(
    os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
    decode_responses=True,
    # If Redis is unreachable, find out in seconds rather than hanging.
    socket_connect_timeout=2,
    socket_timeout=2,
)
rate_limiter = TokenBucketRateLimiter(redis_client)
budget_tracker = BudgetTracker(redis_client)

# --- Resilience setup (Phase 3) ------------------------------------------
# failure_threshold=3: open the circuit after 3 consecutive failures on a
# target. reset_timeout=20s: fairly short for local demo purposes — in
# production this is usually 30-60s so you don't flap during brief blips.
circuit_breakers = CircuitBreakerRegistry(failure_threshold=3, reset_timeout_seconds=20.0)
health_monitor = HealthMonitor()
# Off unless asked for: it lets an admin deliberately break models. See /v1/simulated-outages.
outages = OutageSimulator(enabled=os.environ.get("ENABLE_OUTAGE_SIMULATION", "").lower() in ("1", "true", "yes"))

# --- Storage and access control ------------------------------------------
store = Store(
    os.environ.get("GATEWAY_DB_PATH", "data/gateway.db"),
    retention_days=float(os.environ.get("HISTORY_RETENTION_DAYS", 30)),
    seed_teams=TEAM_CONFIGS,
)
_saved_teams = store.load_teams()
TEAM_CONFIGS.clear()
TEAM_CONFIGS.update(_saved_teams)

admin_key = validate_admin_key(os.environ.get("ADMIN_API_KEY"))


@asynccontextmanager
async def lifespan(_: FastAPI):
    if admin_key is None:
        logger.warning("ADMIN_API_KEY is not set: anyone who can reach this gateway has full access to it")
    yield
    await wait_for_background()
    await redis_client.aclose()
    store.close()


app = FastAPI(title="LLM Gateway", version="0.8.0", lifespan=lifespan)

# Browsers block a page on one origin from calling an API on another unless
# the API opts in. The defaults are the Vite dev server's addresses.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in os.environ.get(
        "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if o.strip()],
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
    expose_headers=["X-Request-ID", "X-RateLimit-Remaining", "X-Budget-Remaining-USD", "Retry-After"],
)


@app.exception_handler(RedisError)
async def redis_unavailable(_, exc: RedisError):
    logger.error(f"Redis unavailable: {exc}")
    return JSONResponse(status_code=503, content={"detail": REDIS_DOWN})


REDIS_DOWN = "the gateway can't reach Redis, so it can't check limits; try again shortly"


# --- Dependencies ---------------------------------------------------------
_bearer = HTTPBearer(auto_error=False, description="Admin key or team API key. Not needed if ADMIN_API_KEY is unset.")


async def current_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    header = f"{credentials.scheme} {credentials.credentials}" if credentials else None
    return await authenticate(header, admin_key, store)


Caller = Annotated[Principal, Depends(current_principal)]


async def require_admin(principal: Caller) -> None:
    if not principal.is_admin:
        raise HTTPException(status_code=403, detail="this needs the admin key")


AdminOnly = Depends(require_admin)
TeamId = Annotated[str, Path(pattern=TEAM_ID_PATTERN)]
TeamFilter = Annotated[str | None, Query(pattern=TEAM_ID_PATTERN)]


# --- Operations -----------------------------------------------------------
@app.get("/health")
async def health(response: Response):
    """Can the gateway serve requests? Redis counts, because without it no
    request passes the rate limit check. Providers don't: losing one is
    exactly what the gateway is built to ride out (see /v1/providers)."""
    try:
        await redis_client.ping()
        return {"status": "ok", "redis": "up"}
    except RedisError:
        response.status_code = 503
        return {"status": "degraded", "redis": "down"}


@app.get("/metrics")
async def metrics():
    """
    Prometheus scrapes this endpoint on an interval (typically every 15s)
    to pull the current values of every metric defined in app/core/metrics.py.
    """
    for target, state in circuit_breakers.snapshot().items():
        set_circuit_breaker_gauge(target, state)
    return PlainTextResponse(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/v1/me")
async def me(principal: Caller):
    """What a login screen needs: is a key required, and what is mine good for?
    (A 401 from here means one is required and this one is missing or wrong.)"""
    return {"auth_required": admin_key is not None, "role": principal.role, "team_id": principal.team_id}


@app.get("/v1/models", dependencies=[Depends(current_principal)])
async def list_models():
    """List the logical tiers callers can request, and what they currently
    resolve to."""
    return {
        tier: {
            "primary": {"provider": cfg.primary.provider_name, "model": cfg.primary.model_id},
            "fallbacks": [
                {"provider": f.provider_name, "model": f.model_id} for f in cfg.fallbacks
            ],
        }
        for tier, cfg in registry.tiers.items()
    }


@app.get("/v1/circuit-breakers", dependencies=[Depends(current_principal)])
async def circuit_breaker_status():
    """Just the state (closed/open/half_open) of each target. /v1/providers
    has the detail behind it."""
    return circuit_breakers.snapshot()


@app.get("/v1/providers", dependencies=[Depends(current_principal)])
async def provider_status():
    """Every provider with a live health check, and every model the tiers can
    route to with its circuit breaker. `reachable` is a probe made now; the
    breaker reflects real traffic. They can disagree: a provider can answer
    probes while one of its models fails."""
    reachable = await health_monitor.check(registry.providers)
    tiers_by_target: dict[tuple[str, str], list[str]] = {}
    for tier, cfg in registry.tiers.items():
        for target in [cfg.primary, *cfg.fallbacks]:
            tiers_by_target.setdefault((target.provider_name, target.model_id), []).append(tier)

    targets = []
    for (provider, model), tiers in tiers_by_target.items():
        breaker = circuit_breakers.get(provider, model)
        targets.append({
            "provider": provider,
            "model": model,
            "tiers": tiers,
            "circuit": breaker.state.value,
            "consecutive_failures": breaker.consecutive_failures,
            "failure_threshold": breaker.failure_threshold,
            "retry_in_seconds": breaker.retry_in_seconds(),
            "last_error": breaker.last_error,
            "simulated_outage_ends_in_seconds": outages.ends_in(provider, model) if outages.enabled else None,
        })
    return {
        "providers": [{"name": name, "reachable": up} for name, up in reachable.items()],
        "targets": targets,
        "simulation_enabled": outages.enabled,
    }


# --- Simulated outages (demo feature, off by default) ---------------------
class OutageRequest(BaseModel):
    provider: str
    model: str
    duration_seconds: float = Field(30, ge=1, le=MAX_DURATION_SECONDS)


def _require_simulation() -> None:
    if not outages.enabled:
        raise HTTPException(status_code=404, detail="outage simulation is off; set ENABLE_OUTAGE_SIMULATION=true")


@app.post("/v1/simulated-outages", status_code=201, dependencies=[AdminOnly])
async def start_outage(body: OutageRequest):
    """Make one model fail for a while, so the circuit breaker and fallback
    can be watched in action. Ends by itself after `duration_seconds`."""
    _require_simulation()
    used = {
        (t.provider_name, t.model_id)
        for cfg in registry.tiers.values() for t in [cfg.primary, *cfg.fallbacks]
    }
    if (body.provider, body.model) not in used:
        raise HTTPException(status_code=400, detail=f"no tier uses {body.provider}/{body.model}")
    outages.start(body.provider, body.model, body.duration_seconds)
    return {"provider": body.provider, "model": body.model, "ends_in_seconds": body.duration_seconds}


@app.delete("/v1/simulated-outages", dependencies=[AdminOnly])
async def end_outages():
    """End every simulated outage at once. The circuit breakers recover on their own."""
    _require_simulation()
    return {"ended": outages.clear()}


# --- Chat -----------------------------------------------------------------
@app.post("/v1/chat/completions", response_model=ChatResponse)
async def chat_completions(request: ChatRequest, response: Response, principal: Caller):
    """
    Send a chat request to a tier. With `"stream": true` the answer arrives as
    server-sent events instead: `start`, then `delta` repeatedly, then `done`
    (or `error`).
    """
    team_id = principal.scope(request.team_id)
    if team_id is None:
        raise HTTPException(status_code=400, detail="team_id is required")
    # Before the limits, so that a typo in the tier doesn't use up a request.
    try:
        tier_config = registry.get_tier(request.model)
    except KeyError as e:
        raise HTTPException(status_code=400, detail=e.args[0])

    team = get_team_config(team_id)
    tracker = RequestTracker(team_id, request.model, request.stream, store, budget_tracker)

    async def reject(outcome: str, status_code: int, detail: str, error: str | None = None, **headers: str):
        await tracker.finish(outcome, status_code, error=error or detail)
        # Headers for an error response MUST go on the HTTPException: FastAPI
        # discards anything set on `response` once an exception is raised.
        raise HTTPException(status_code, detail, headers={"X-Request-ID": tracker.id, **headers})

    # --- Gates: rate limit, then budget --------------------------------
    try:
        rl_result = await rate_limiter.check(
            team_id=team.team_id,
            capacity=team.burst_capacity,
            requests_per_minute=team.requests_per_minute,
        )
        budget_status = await budget_tracker.check(team.team_id, team.daily_budget_usd)
    except RedisError as e:
        # Fail closed: letting traffic through unchecked would turn a Redis
        # outage into unlimited spending.
        logger.error(f"Redis unavailable: {e}")
        await reject("error", 503, REDIS_DOWN, **{"Retry-After": "5"})

    if not rl_result.allowed:
        await reject(
            "rate_limited", 429,
            f"rate limit exceeded for team '{team.team_id}'; retry after {rl_result.retry_after_seconds:.1f}s",
            **{"Retry-After": str(round(rl_result.retry_after_seconds, 1))},
        )
    if budget_status.over_budget:
        await reject(
            "budget_exceeded", 402,  # Payment Required — the semantically correct code here
            f"team '{team.team_id}' has exceeded its daily budget "
            f"(${budget_status.spent_usd:.4f} / ${budget_status.limit_usd:.2f})",
        )

    # --- Call through the resilience layer ------------------------------
    call = stream_with_resilience if request.stream else complete_with_resilience
    try:
        result = await call(
            request, tier_config, registry, circuit_breakers,
            deadline_seconds=REQUEST_DEADLINE_SECONDS, attempts=tracker.attempts, outages=outages,
        )
    except ProviderError as e:
        if e.caused_by_caller:
            await reject("bad_request", 400, f"the model rejected this request: {e}", e.message)
        # Every target in the primary + fallback chain failed or was
        # circuit-open. This is now a genuine "the whole tier is down"
        # situation, not just "one provider hiccuped."
        await reject(
            "error", 504 if e.timed_out else 502,
            f"all providers unavailable for tier '{request.model}': {e}", e.message,
        )

    # Surface rate limit headroom to the caller — standard practice so
    # well-behaved clients can self-throttle before hitting 429s.
    headers = {"X-Request-ID": tracker.id, "X-RateLimit-Remaining": str(round(rl_result.tokens_remaining, 2))}

    if request.stream:
        tracker.mark_first_token()
        provider = registry.get_provider(result.provider)
        return EventStreamResponse(chat_events(request, result, provider, tracker), headers)

    await tracker.finish(
        "success", 200, provider=result.provider, model=result.model, cost_usd=result.cost_usd,
        input_tokens=result.usage.input_tokens, output_tokens=result.usage.output_tokens,
        served_by_fallback=result.served_by_fallback,
    )
    response.headers.update(headers)
    response.headers["X-Budget-Remaining-USD"] = f"{max(0.0, budget_status.remaining_usd - result.cost_usd):.4f}"
    result.request_id = tracker.id
    return result


# --- History and stats ----------------------------------------------------
Outcome = Literal["success", "rate_limited", "budget_exceeded", "bad_request", "error", "cancelled"]


@app.get("/v1/requests")
async def list_requests(
    principal: Caller,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[int | None, Query(description="`next_cursor` from the previous page")] = None,
    team_id: TeamFilter = None,
    outcome: Outcome | None = None,
    tier: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    served_by_fallback: bool | None = None,
):
    """Request history, newest first."""
    return await store.list_requests(
        limit, cursor, team_id=principal.scope(team_id), outcome=outcome, tier=tier,
        provider=provider, model=model, served_by_fallback=served_by_fallback,
    )


@app.get("/v1/requests/{request_id}")
async def get_request(request_id: str, principal: Caller):
    """One request, including every attempt made on its way through the
    fallback chain."""
    item = await store.get_request(request_id)
    if item is None or not (principal.is_admin or item["team_id"] == principal.team_id):
        raise HTTPException(status_code=404, detail="no such request")
    return item


@app.get("/v1/stats")
async def stats(
    principal: Caller,
    window: Annotated[str, Query(pattern=f"^({'|'.join(WINDOWS)})$", description=", ".join(WINDOWS))] = "1h",
    team_id: TeamFilter = None,
):
    """Totals, latency percentiles, a chart-ready time series, and breakdowns
    by model and team. `estimated_savings` is what the same tokens would have
    cost at a reference price, minus what they actually cost; each breakdown
    row carries its own `reference_cost_usd`. `window=today` is since midnight
    UTC, the others are the last N minutes, hours or days."""
    result = await store.stats(window, principal.scope(team_id))
    result["estimated_savings"] = estimate_savings(result["totals"])
    for row in (*result["by_team"], *result["by_model"]):
        row["reference_cost_usd"] = reference_cost(row)
    return result


# Reference price for the "estimated savings" figure: USD per million tokens.
# It is an assumption (GPT-4o's list price when this was written), not something
# the gateway can know. Change it with the environment variables if prices move.
REFERENCE_MODEL = os.environ.get("REFERENCE_MODEL", "GPT-4o")
REFERENCE_INPUT_PER_M = float(os.environ.get("REFERENCE_INPUT_PER_M", "2.50"))
REFERENCE_OUTPUT_PER_M = float(os.environ.get("REFERENCE_OUTPUT_PER_M", "10.00"))


def reference_cost(counts: dict) -> float:
    """What these tokens would have cost at the reference price."""
    cost = (counts["input_tokens"] * REFERENCE_INPUT_PER_M
            + counts["output_tokens"] * REFERENCE_OUTPUT_PER_M) / 1_000_000
    return round(cost, 6)


def estimate_savings(totals: dict) -> dict:
    would_cost = reference_cost(totals)
    return {
        "reference_model": REFERENCE_MODEL,
        "would_have_cost_usd": would_cost,
        "saved_usd": round(max(0.0, would_cost - totals["cost_usd"]), 6),
    }


# --- Teams and API keys ---------------------------------------------------
class TeamLimits(BaseModel):
    requests_per_minute: int = Field(..., ge=1, le=1_000_000, description="Sustained rate")
    burst_capacity: int = Field(..., ge=1, le=1_000_000, description="Most requests allowed at once")
    daily_budget_usd: float = Field(..., ge=0, le=1_000_000, description="0 blocks the team entirely")


class NewKey(BaseModel):
    name: str = Field(..., min_length=1, max_length=100, description="Where this key will be used")


def _existing_team(team_id: str) -> TeamConfig:
    if team_id not in TEAM_CONFIGS:
        raise HTTPException(status_code=404, detail=f"no team named '{team_id}'")
    return TEAM_CONFIGS[team_id]


async def _team_with_usage(team: TeamConfig) -> dict:
    budget = await budget_tracker.check(team.team_id, team.daily_budget_usd)
    return {
        **asdict(team),
        "usage": {
            "spent_today_usd": budget.spent_usd,
            "budget_remaining_usd": budget.remaining_usd,
            "budget_warning": budget.warning,
            "over_budget": budget.over_budget,
            "requests_available_now": int(await rate_limiter.peek(
                team.team_id, team.burst_capacity, team.requests_per_minute)),
        },
    }


@app.get("/v1/teams")
async def list_teams(principal: Caller):
    """Limits and current usage. A team key sees only its own team."""
    return [
        await _team_with_usage(team) for team in sorted(TEAM_CONFIGS.values(), key=lambda t: t.team_id)
        if principal.is_admin or team.team_id == principal.team_id
    ]


@app.get("/v1/teams/{team_id}")
async def get_team(team_id: TeamId, principal: Caller):
    principal.scope(team_id)
    return await _team_with_usage(_existing_team(team_id))


@app.put("/v1/teams/{team_id}", dependencies=[AdminOnly])
async def save_team(team_id: TeamId, limits: TeamLimits):
    """Create a team or change its limits. Applies from the next request."""
    team = TeamConfig(team_id=team_id, **limits.model_dump())
    await store.save_team(team)
    TEAM_CONFIGS[team_id] = team
    return await _team_with_usage(team)


@app.delete("/v1/teams/{team_id}", status_code=204, dependencies=[AdminOnly])
async def delete_team(team_id: TeamId):
    """Delete a team and revoke its API keys. Its request history is kept."""
    _existing_team(team_id)
    await store.delete_team(team_id)
    TEAM_CONFIGS.pop(team_id, None)


@app.get("/v1/teams/{team_id}/keys", dependencies=[AdminOnly])
async def list_team_keys(team_id: TeamId):
    _existing_team(team_id)
    return await store.list_keys(team_id)


@app.post("/v1/teams/{team_id}/keys", status_code=201, dependencies=[AdminOnly])
async def create_team_key(team_id: TeamId, body: NewKey):
    """The `key` in the response can't be retrieved again."""
    if admin_key is None:
        # Anyone can call this while the gateway is open. A key made now
        # would keep working after it was locked down.
        raise HTTPException(status_code=409, detail="set ADMIN_API_KEY before creating team keys")
    _existing_team(team_id)
    return await store.create_key(team_id, body.name)


@app.delete("/v1/keys/{key_id}", status_code=204, dependencies=[AdminOnly])
async def revoke_key(key_id: str):
    if not await store.revoke_key(key_id):
        raise HTTPException(status_code=404, detail="no such key")


# --- Web UI ---------------------------------------------------------------
# Last, so the catch-all route sits behind every API route. Only present once
# the frontend has been built (the Docker image does this).
mount_frontend(app, FilePath(os.environ.get("FRONTEND_DIST", FilePath(__file__).resolve().parent.parent / "frontend" / "dist")))
