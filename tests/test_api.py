"""
Tests for what the frontend depends on: streaming, request history, stats,
team management, API keys, and clear failures. Like test_integration.py,
these run the real app with only Redis and the LLM providers faked.
"""
import asyncio
import json
import time

import fakeredis.aioredis
import pytest
import redis.asyncio as redis
from fastapi.testclient import TestClient

import app.main as gateway
from app.core.budget import BudgetTracker
from app.core.circuit_breaker import CircuitBreakerRegistry
from app.core.health import HealthMonitor
from app.core.outages import OutageSimulator
from app.core.rate_limiter import TokenBucketRateLimiter
from app.core.registry import ModelRegistry, ModelTarget
from app.core.resilience import stream_with_resilience
from app.core.schemas import ChatRequest, ProviderError
from app.core.store import RequestRecord, Store
from app.core.streaming import chat_events, wait_for_background
from app.core.teams import TEAM_CONFIGS, TeamConfig
from app.core.tracker import RequestTracker
from app.providers.base import LLMProvider, StreamChunk

ADMIN_KEY = "test-admin-key-0123456789"
ADMIN = {"Authorization": f"Bearer {ADMIN_KEY}"}


class FakeLLM(LLMProvider):
    """Answers "Hello world" at $1 per token, unless told to fail."""
    input_price_per_1m = output_price_per_1m = 1_000_000.0

    def __init__(self, name, error=None, break_midway=False, hang=False):
        self.name, self.error, self.break_midway, self.hang = name, error, break_midway, hang
        self.calls = 0
        self.stream_closed = False

    async def _before(self):
        self.calls += 1
        if self.hang:
            await asyncio.sleep(60)
        if self.error:
            raise self.error

    async def _call(self, request, model_id):
        await self._before()
        return "Hello world", 2, 3, "stop"

    async def _stream(self, request, model_id):
        try:
            await self._before()
            yield StreamChunk(content="Hello ")
            if self.break_midway:
                raise ProviderError(self.name, "connection lost", retryable=True)
            yield StreamChunk(content="world")
            yield StreamChunk(finish_reason="stop", input_tokens=2, output_tokens=3)
        finally:
            self.stream_closed = True

    async def health_check(self):
        return self.error is None


def outage(name="main"):
    return ProviderError(name, "HTTP 503: down", retryable=False, status_code=503)


@pytest.fixture
def client(monkeypatch):
    fake_redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(gateway, "redis_client", fake_redis)
    monkeypatch.setattr(gateway, "rate_limiter", TokenBucketRateLimiter(fake_redis))
    monkeypatch.setattr(gateway, "budget_tracker", BudgetTracker(fake_redis))
    monkeypatch.setattr(gateway, "circuit_breakers", CircuitBreakerRegistry(1, 20.0))
    monkeypatch.setattr(gateway, "health_monitor", HealthMonitor())
    monkeypatch.setattr(gateway, "store", Store(":memory:"))
    teams = dict(TEAM_CONFIGS)
    TEAM_CONFIGS.clear()
    for name in ("alpha", "beta"):
        TEAM_CONFIGS[name] = TeamConfig(name, requests_per_minute=60, burst_capacity=20, daily_budget_usd=100.0)
        asyncio.run(gateway.store.save_team(TEAM_CONFIGS[name]))
    yield TestClient(gateway.app)
    TEAM_CONFIGS.clear()
    TEAM_CONFIGS.update(teams)


@pytest.fixture
def use(monkeypatch):
    """use(main, backup) makes those two the primary and fallback of 'fast'."""
    def install(*llms):
        registry = ModelRegistry({p.name: p for p in llms})
        first, *rest = [ModelTarget(p.name, f"{p.name}-model") for p in llms]
        registry.register_tier("fast", first, rest)
        monkeypatch.setattr(gateway, "registry", registry)
    return install


@pytest.fixture
def locked(monkeypatch):
    monkeypatch.setattr(gateway, "admin_key", ADMIN_KEY)


def chat(client, headers=None, **overrides):
    body = {"model": "fast", "team_id": "alpha", "messages": [{"role": "user", "content": "hi"}], **overrides}
    body = {k: v for k, v in body.items() if v is not None}
    return client.post("/v1/chat/completions", json=body, headers=headers)


def events(response):
    parsed = []
    for block in response.text.strip().split("\n\n"):
        name, data = block.split("\n")
        parsed.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return parsed


def logged(client, request_id, **kw):
    return client.get(f"/v1/requests/{request_id}", **kw).json()


# --- Streaming ------------------------------------------------------------
def test_stream_delivers_text_then_totals(client, use):
    use(FakeLLM("main"))
    resp = chat(client, stream=True)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")

    got = events(resp)
    assert [name for name, _ in got] == ["start", "delta", "delta", "done"]
    assert "".join(d["content"] for n, d in got if n == "delta") == "Hello world"
    done = got[-1][1]
    assert done["usage"] == {"input_tokens": 2, "output_tokens": 3}
    assert done["cost_usd"] == 5.0

    item = logged(client, resp.headers["X-Request-ID"])
    assert (item["outcome"], item["stream"], item["cost_usd"]) == ("success", True, 5.0)
    assert item["first_token_ms"] <= item["latency_ms"]
    assert client.get("/v1/teams/alpha").json()["usage"]["spent_today_usd"] == 5.0


def test_stream_falls_back_before_the_first_token(client, use):
    use(FakeLLM("main", error=outage()), FakeLLM("backup"))
    got = events(chat(client, stream=True))
    assert got[0][1]["provider"] == "backup"
    assert got[0][1]["served_by_fallback"] is True


def test_stream_outage_is_a_real_http_error(client, use):
    use(FakeLLM("main", error=outage()))
    assert chat(client, stream=True).status_code == 502


def test_stream_broken_midway_reports_error_and_trips_breaker(client, use):
    backup = FakeLLM("backup")
    use(FakeLLM("main", break_midway=True), backup)
    resp = chat(client, stream=True)
    assert [name for name, _ in events(resp)] == ["start", "delta", "error"]
    assert backup.calls == 0, "must not splice a second model's answer onto the first"
    assert client.get("/v1/circuit-breakers").json()["main:main-model"] == "open"

    item = logged(client, resp.headers["X-Request-ID"])
    assert (item["outcome"], item["tokens_estimated"]) == ("error", True)
    assert item["attempts"][0]["outcome"] == "failed"
    assert item["cost_usd"] > 0


def test_caller_hanging_up_stops_generation_and_is_still_billed(client, use):
    llm = FakeLLM("main")
    use(llm)
    request = ChatRequest(model="fast", team_id="alpha", stream=True, messages=[{"role": "user", "content": "hi"}])

    async def run():
        tracker = RequestTracker("alpha", "fast", True, gateway.store, gateway.budget_tracker)
        stream = await stream_with_resilience(
            request, gateway.registry.get_tier("fast"), gateway.registry, gateway.circuit_breakers,
            attempts=tracker.attempts)
        sse = chat_events(request, stream, llm, tracker)
        await anext(sse)  # start
        await anext(sse)  # first delta
        await sse.aclose()
        await wait_for_background()
        return await gateway.store.get_request(tracker.id)

    item = asyncio.run(run())
    assert llm.stream_closed
    assert (item["outcome"], item["tokens_estimated"]) == ("cancelled", True)
    assert item["cost_usd"] == 3.0  # "hi" -> 1 token, "Hello " -> 2 tokens
    assert gateway.circuit_breakers.snapshot()["main:main-model"] == "closed"


# --- Failure handling -----------------------------------------------------
def test_bad_request_is_a_400_and_does_not_trip_the_breaker(client, use):
    use(FakeLLM("main", error=ProviderError("main", "HTTP 400: bad", retryable=False, status_code=400)))
    assert chat(client).status_code == 400
    assert client.get("/v1/circuit-breakers").json()["main:main-model"] == "closed"
    assert client.get("/v1/requests").json()["items"][0]["outcome"] == "bad_request"


def test_timeout_goes_straight_to_the_fallback(client, use):
    slow = FakeLLM("main", error=ProviderError("main", "timed out", retryable=True, timed_out=True))
    use(slow, FakeLLM("backup"))
    assert chat(client).json()["provider"] == "backup"
    assert slow.calls == 1


@pytest.mark.parametrize("stream", [False, True])
def test_deadline_bounds_the_whole_request(client, use, monkeypatch, stream):
    monkeypatch.setattr(gateway, "REQUEST_DEADLINE_SECONDS", 0.1)
    use(FakeLLM("main", hang=True), FakeLLM("backup", hang=True))
    start = time.monotonic()
    assert chat(client, stream=stream).status_code == 504
    assert time.monotonic() - start < 5


def test_redis_outage_is_reported_clearly(client, use, monkeypatch):
    llm = FakeLLM("main")
    use(llm)
    dead = redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=1)
    monkeypatch.setattr(gateway, "redis_client", dead)
    monkeypatch.setattr(gateway, "rate_limiter", TokenBucketRateLimiter(dead))
    monkeypatch.setattr(gateway, "budget_tracker", BudgetTracker(dead))

    resp = chat(client)
    assert resp.status_code == 503 and "Redis" in resp.json()["detail"]
    assert llm.calls == 0, "must not spend money it can't account for"
    assert client.get("/health").status_code == 503
    assert client.get("/v1/teams").status_code == 503
    assert client.get("/v1/requests").json()["items"][0]["status_code"] == 503


@pytest.mark.parametrize("bad", [
    {"messages": []}, {"temperature": 99}, {"temperature": -1}, {"max_tokens": 0}, {"team_id": "no spaces"},
])
def test_invalid_input_is_rejected(client, use, bad):
    use(FakeLLM("main"))
    assert chat(client, **bad).status_code == 422


def test_unknown_teams_do_not_share_a_bucket(client, use):
    use(FakeLLM("main", error=outage()))
    for _ in range(6):
        last = chat(client, team_id="stranger-1")
    assert last.status_code == 429
    assert chat(client, team_id="stranger-2").status_code != 429
    assert "stranger" not in client.get("/metrics").text


def test_browser_access_is_limited_to_configured_origins(client):
    def preflight(origin):
        return client.options("/v1/chat/completions", headers={
            "Origin": origin, "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type"})
    assert preflight("http://localhost:5173").headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "access-control-allow-origin" not in preflight("https://evil.example").headers


# --- History, stats, provider status ---------------------------------------
def test_history_shows_the_path_through_the_fallback_chain(client, use):
    use(FakeLLM("main", error=outage()), FakeLLM("backup"))
    first = logged(client, chat(client).json()["request_id"])
    assert [(a["provider"], a["outcome"]) for a in first["attempts"]] == [("main", "failed"), ("backup", "success")]
    second = logged(client, chat(client).json()["request_id"])
    assert [(a["provider"], a["outcome"]) for a in second["attempts"]] == [("main", "skipped"), ("backup", "success")]


def test_history_pages_are_stable_while_requests_arrive(client, use):
    use(FakeLLM("main"))
    ids = [chat(client).json()["request_id"] for _ in range(5)]
    page1 = client.get("/v1/requests?limit=2").json()
    chat(client)
    page2 = client.get(f"/v1/requests?limit=2&cursor={page1['next_cursor']}").json()
    page3 = client.get(f"/v1/requests?limit=2&cursor={page2['next_cursor']}").json()
    assert [i["id"] for p in (page1, page2, page3) for i in p["items"]] == ids[::-1]
    assert page3["next_cursor"] is None


def test_history_filters(client, use):
    use(FakeLLM("main"))
    chat(client)
    chat(client, team_id="beta")
    assert [i["team_id"] for i in client.get("/v1/requests?team_id=beta").json()["items"]] == ["beta"]
    assert client.get("/v1/requests?outcome=error").json()["items"] == []
    assert client.get("/v1/requests?outcome=nonsense").status_code == 422


def test_stats_add_up(client, use):
    for i in range(100):
        asyncio.run(gateway.store.record_request(RequestRecord(
            id=str(i), team_id="alpha" if i < 60 else "beta", tier="fast", provider="p", model="m",
            outcome="success" if i < 90 else "error", latency_ms=float(i), cost_usd=0.5, input_tokens=1)))
    asyncio.run(gateway.store.record_request(RequestRecord(
        id="old", team_id="alpha", tier="fast", created_at=time.time() - 7200)))

    s = client.get("/v1/stats?window=1h").json()
    assert (s["totals"]["requests"], s["totals"]["successes"], s["totals"]["errors"]) == (100, 90, 10)
    assert s["totals"]["cost_usd"] == 50.0
    assert (s["totals"]["p50_latency_ms"], s["totals"]["p95_latency_ms"]) == (45.0, 85.0)
    assert len(s["series"]) == 60
    assert sum(point["requests"] for point in s["series"]) == 100
    assert {t["team_id"]: t["requests"] for t in s["by_team"]} == {"alpha": 60, "beta": 40}
    assert client.get("/v1/stats?window=24h").json()["totals"]["requests"] == 101


def test_stats_estimate_savings_against_a_reference_price(client, use, monkeypatch):
    monkeypatch.setattr(gateway, "REFERENCE_INPUT_PER_M", 2.0)
    monkeypatch.setattr(gateway, "REFERENCE_OUTPUT_PER_M", 10.0)
    asyncio.run(gateway.store.record_request(RequestRecord(
        id="a", team_id="alpha", tier="fast", provider="p", model="m", outcome="success",
        input_tokens=1_000_000, output_tokens=500_000, cost_usd=1.0)))
    saved = client.get("/v1/stats").json()["estimated_savings"]
    assert saved["would_have_cost_usd"] == 7.0  # 2 + 5
    assert saved["saved_usd"] == 6.0            # minus the 1.0 actually spent
    assert saved["reference_model"]


def test_spend_today_starts_at_midnight_utc_and_breaks_down_by_team_and_model(client, use, monkeypatch):
    monkeypatch.setattr(gateway, "REFERENCE_INPUT_PER_M", 2.0)
    monkeypatch.setattr(gateway, "REFERENCE_OUTPUT_PER_M", 10.0)
    midnight = time.time() // 86_400 * 86_400
    for id, team, created_at, cost in (("now", "alpha", time.time(), 1.0), ("early", "beta", midnight, 2.0),
                                       ("yesterday", "alpha", midnight - 1, 4.0)):
        asyncio.run(gateway.store.record_request(RequestRecord(
            id=id, team_id=team, tier="fast", created_at=created_at, provider="p", model="m",
            outcome="success", input_tokens=1_000_000, output_tokens=100_000, cost_usd=cost)))

    today = client.get("/v1/stats?window=today").json()
    assert today["totals"]["cost_usd"] == 3.0  # not yesterday's 4.0
    assert {t["team_id"]: (t["cost_usd"], t["reference_cost_usd"]) for t in today["by_team"]} == {
        "alpha": (1.0, 3.0), "beta": (2.0, 3.0)}
    assert [(m["model"], m["cost_usd"], m["reference_cost_usd"]) for m in today["by_model"]] == [("m", 3.0, 6.0)]
    assert sum(point["cost_usd"] for point in today["series"]) == 3.0
    assert client.get("/v1/stats?window=30d").json()["totals"]["cost_usd"] == 7.0


def test_stats_with_no_traffic(client):
    s = client.get("/v1/stats").json()
    assert s["totals"]["requests"] == 0 and s["totals"]["p95_latency_ms"] is None
    assert len(s["series"]) == 60


def test_provider_status_explains_an_open_circuit(client, use):
    use(FakeLLM("main", error=outage()), FakeLLM("backup"))
    chat(client)
    status = client.get("/v1/providers").json()
    assert {p["name"]: p["reachable"] for p in status["providers"]} == {"main": False, "backup": True}
    main, backup = status["targets"]
    assert main["circuit"] == "open" and 0 < main["retry_in_seconds"] <= 20 and "503" in main["last_error"]
    assert backup["circuit"] == "closed" and backup["retry_in_seconds"] is None


# --- Teams and keys --------------------------------------------------------
def test_team_limits_can_be_edited_and_apply_at_once(client, use):
    use(FakeLLM("main"))
    limits = {"requests_per_minute": 1, "burst_capacity": 1, "daily_budget_usd": 50}
    assert client.put("/v1/teams/gamma", json=limits).json()["usage"]["requests_available_now"] == 1
    assert chat(client, team_id="gamma").status_code == 200
    assert chat(client, team_id="gamma").status_code == 429
    assert client.get("/v1/teams/gamma").json()["usage"]["requests_available_now"] == 0
    assert client.put("/v1/teams/gamma", json={**limits, "burst_capacity": 0}).status_code == 422
    assert client.delete("/v1/teams/gamma").status_code == 204
    assert client.get("/v1/teams/gamma").status_code == 404


def test_everything_needs_a_key_once_locked(client, use, locked):
    use(FakeLLM("main"))
    assert chat(client).status_code == 401
    for path in ("me", "models", "circuit-breakers", "providers", "requests", "requests/x", "stats",
                 "teams", "teams/alpha", "teams/alpha/keys"):
        assert client.get(f"/v1/{path}").status_code == 401, path
        assert client.get(f"/v1/{path}", headers={"Authorization": "Bearer wrong"}).status_code == 401, path
    assert client.get("/health").status_code == 200
    assert client.get("/v1/me", headers=ADMIN).json() == {"auth_required": True, "role": "admin", "team_id": None}


def test_team_key_is_confined_to_its_own_team(client, use, locked):
    use(FakeLLM("main"))
    created = client.post("/v1/teams/alpha/keys", json={"name": "ci"}, headers=ADMIN).json()
    key = {"Authorization": f"Bearer {created['key']}"}

    assert chat(client, key, team_id=None).status_code == 200, "the key already says which team"
    assert chat(client, key, team_id="beta").status_code == 403
    beta_id = chat(client, ADMIN, team_id="beta").json()["request_id"]

    assert client.get("/v1/me", headers=key).json()["team_id"] == "alpha"
    assert {i["team_id"] for i in client.get("/v1/requests", headers=key).json()["items"]} == {"alpha"}
    assert client.get("/v1/requests?team_id=beta", headers=key).status_code == 403
    assert client.get(f"/v1/requests/{beta_id}", headers=key).status_code == 404
    assert client.get("/v1/stats", headers=key).json()["totals"]["requests"] == 1
    assert client.get("/v1/stats?team_id=beta", headers=key).status_code == 403
    assert [t["team_id"] for t in client.get("/v1/teams", headers=key).json()] == ["alpha"]
    assert client.get("/v1/teams/beta", headers=key).status_code == 403

    limits = {"requests_per_minute": 999, "burst_capacity": 999, "daily_budget_usd": 999}
    assert client.put("/v1/teams/alpha", json=limits, headers=key).status_code == 403
    assert client.delete("/v1/teams/alpha", headers=key).status_code == 403
    assert client.get("/v1/teams/alpha/keys", headers=key).status_code == 403
    assert client.post("/v1/teams/alpha/keys", json={"name": "x"}, headers=key).status_code == 403
    assert client.delete(f"/v1/keys/{created['id']}", headers=key).status_code == 403


def test_keys_are_shown_once_and_can_be_revoked(client, use, locked):
    def make():
        created = client.post("/v1/teams/alpha/keys", json={"name": "ci"}, headers=ADMIN).json()
        return created["id"], {"Authorization": f"Bearer {created['key']}"}

    key_id, key = make()
    listed = client.get("/v1/teams/alpha/keys", headers=ADMIN).json()
    assert listed[0]["id"] == key_id and "key" not in listed[0] and "key_hash" not in listed[0]
    assert client.delete(f"/v1/keys/{key_id}", headers=ADMIN).status_code == 204
    assert client.get("/v1/me", headers=key).status_code == 401

    _, key = make()
    client.delete("/v1/teams/alpha", headers=ADMIN)
    assert client.get("/v1/me", headers=key).status_code == 401, "deleting a team revokes its keys"


def test_keys_cannot_be_created_while_the_gateway_is_open(client):
    assert client.post("/v1/teams/alpha/keys", json={"name": "x"}).status_code == 409


# --- Storage ---------------------------------------------------------------
def test_data_survives_a_restart_and_old_history_is_pruned(tmp_path):
    path = str(tmp_path / "nested" / "gateway.db")
    seeds = {name: TeamConfig(name, 1, 1, 1.0) for name in ("seed", "unwanted")}

    async def first_run(store):
        await store.delete_team("unwanted")
        await store.save_team(TeamConfig("seed", 42, 1, 1.0))
        await store.record_request(RequestRecord(id="new", team_id="t", tier="fast"))
        await store.record_request(RequestRecord(id="old", team_id="t", tier="fast", created_at=time.time() - 31 * 86400))

    store = Store(path, seed_teams=seeds)
    asyncio.run(first_run(store))
    store.close()

    store = Store(path, seed_teams=seeds)
    teams = store.load_teams()
    assert list(teams) == ["seed"] and teams["seed"].requests_per_minute == 42
    assert [i["id"] for i in asyncio.run(store.list_requests(10))["items"]] == ["new"]
    store.close()


# --- Simulated outages -----------------------------------------------------
@pytest.fixture
def simulation(monkeypatch):
    monkeypatch.setattr(gateway, "outages", OutageSimulator(enabled=True))
    return gateway.outages


def break_model(client, provider="main", duration=30, headers=None):
    return client.post("/v1/simulated-outages", headers=headers,
                       json={"provider": provider, "model": f"{provider}-model", "duration_seconds": duration})


def test_outage_simulation_is_off_by_default(client, use):
    use(FakeLLM("main"), FakeLLM("backup"))
    assert break_model(client).status_code == 404
    assert client.delete("/v1/simulated-outages").status_code == 404
    status = client.get("/v1/providers").json()
    assert status["simulation_enabled"] is False
    assert all(t["simulated_outage_ends_in_seconds"] is None for t in status["targets"])


def test_simulated_outage_moves_traffic_to_the_fallback_and_opens_the_breaker(client, use, simulation):
    main, backup = FakeLLM("main"), FakeLLM("backup")
    use(main, backup)
    assert client.get("/v1/providers").json()["simulation_enabled"] is True
    assert break_model(client).status_code == 201

    r = chat(client)
    assert r.status_code == 200 and r.json()["provider"] == "backup" and r.json()["served_by_fallback"] is True
    assert main.calls == 0  # never reached the real provider
    path = client.get(f"/v1/requests/{r.json()['request_id']}").json()["attempts"]
    assert [(a["provider"], a["outcome"], a["error"]) for a in path] == [
        ("main", "failed", "simulated outage"), ("backup", "success", None)]

    # The breaker (threshold 1 in these tests) is now open, so the next request skips main.
    status = client.get("/v1/providers").json()
    main_status = status["targets"][0]
    assert main_status["circuit"] == "open" and 0 < main_status["simulated_outage_ends_in_seconds"] <= 30
    path = client.get(f"/v1/requests/{chat(client).json()['request_id']}").json()["attempts"]
    assert path[0]["outcome"] == "skipped"


def test_simulated_outage_also_applies_to_streams(client, use, simulation):
    use(FakeLLM("main"), FakeLLM("backup"))
    break_model(client)
    r = chat(client, stream=True)
    assert r.status_code == 200
    assert events(r)[0][1]["provider"] == "backup"


def test_breaker_opens_after_three_simulated_failures_and_traffic_recovers(client, use, simulation, monkeypatch):
    monkeypatch.setattr(gateway, "circuit_breakers", CircuitBreakerRegistry(3, 0.05))
    main, backup = FakeLLM("main"), FakeLLM("backup")
    use(main, backup)
    break_model(client, duration=30)
    states = []
    for _ in range(3):
        chat(client)
        states.append(client.get("/v1/providers").json()["targets"][0]["circuit"])
    assert states == ["closed", "closed", "open"]

    gateway.outages.clear()          # the outage ends...
    time.sleep(0.06)                 # ...the cooldown passes...
    r = chat(client)                 # ...and the next request tests main again
    assert r.json()["provider"] == "main" and r.json()["served_by_fallback"] is False
    assert client.get("/v1/providers").json()["targets"][0]["circuit"] == "closed"


def test_simulated_outage_expires_by_itself(client, use, simulation):
    use(FakeLLM("main"), FakeLLM("backup"))
    break_model(client, duration=1)
    assert simulation.ends_in("main", "main-model") is not None
    time.sleep(1.05)
    assert simulation.ends_in("main", "main-model") is None
    assert chat(client).json()["provider"] == "main"


def test_ending_outages_reports_how_many(client, use, simulation):
    use(FakeLLM("main"), FakeLLM("backup"))
    break_model(client, "main")
    break_model(client, "backup")
    assert client.delete("/v1/simulated-outages").json() == {"ended": 2}
    assert client.delete("/v1/simulated-outages").json() == {"ended": 0}


def test_only_models_a_tier_uses_can_be_broken(client, use, simulation):
    use(FakeLLM("main"))
    assert break_model(client, "ghost").status_code == 400
    assert client.post("/v1/simulated-outages", json={"provider": "main", "model": "main-model", "duration_seconds": 999}
                       ).status_code == 422


def test_only_the_admin_can_simulate_outages(client, use, locked, simulation):
    use(FakeLLM("main"))
    assert break_model(client).status_code == 401
    key = client.post("/v1/teams/alpha/keys", json={"name": "ci"}, headers=ADMIN).json()["key"]
    team = {"Authorization": f"Bearer {key}"}
    assert break_model(client, headers=team).status_code == 403
    assert client.delete("/v1/simulated-outages", headers=team).status_code == 403
    assert break_model(client, headers=ADMIN).status_code == 201
