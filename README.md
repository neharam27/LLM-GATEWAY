# LLM Gateway

A production-style API gateway for LLM calls: unified multi-provider
routing, per-team rate limiting and budget enforcement, automatic
failover with circuit breakers, and full observability — built to
demonstrate the reliability-engineering patterns real teams need once
they're running LLMs in production, not just calling an API.

**Stack:** Python 3.11, FastAPI, Redis, Prometheus, Grafana, Docker Compose

## Why this exists

Every team running LLM calls at scale eventually needs: rate limits per
team, budget caps, automatic failover when a provider degrades, and
dashboards to see all of it. This project builds that gateway from
scratch — not a wrapper around an existing tool, but the actual resilience
patterns (token bucket rate limiting, circuit breakers, retry with
backoff, fallback chains) implemented and tested end-to-end.

## Architecture

```
                     ┌─────────────┐
   client ─────────► │   Gateway   │
                     │  (FastAPI)  │
                     └──────┬──────┘
                            │
        ┌───────────────────┼───────────────────┐
        ▼                   ▼                   ▼
  ┌───────────┐      ┌─────────────┐     ┌─────────────┐
  │ Rate Limit │      │   Budget    │     │  Resilience │
  │ (Redis /   │      │  Tracker    │     │   Layer     │
  │ token      │      │  (Redis)    │     │ (retry +    │
  │ bucket)    │      │             │     │  circuit    │
  └───────────┘      └─────────────┘     │  breaker +  │
                                          │  fallback)  │
                                          └──────┬──────┘
                                                 │
                                   ┌─────────────┼─────────────┐
                                   ▼             ▼             ▼
                              ┌────────┐   ┌─────────┐   ┌─────────┐
                              │ Ollama │   │ OpenAI  │   │  (any   │
                              │ (local,│   │ (paid,  │   │ future  │
                              │  free) │   │ optional)│  │provider)│
                              └────────┘   └─────────┘   └─────────┘

  Every request is also instrumented -> Prometheus -> Grafana dashboards
```

## What it does

- **Unified provider interface** — callers request a logical tier
  (`"fast"`, `"balanced"`, `"best"`), never a specific provider or model.
  Swapping providers, or failing over between them, is invisible to callers.
- **Per-team rate limiting** — atomic Redis-backed token bucket (via a Lua
  script), allowing controlled bursts while capping sustained rate.
- **Per-team daily budget caps** — blocks requests once a team exceeds
  their configured daily spend, tracked in real dollars.
- **Automatic resilience** — retries transient failures with exponential
  backoff, trips a circuit breaker after sustained failures (skipping a
  known-bad target instead of retrying it into the ground), and falls back
  to the next provider in the chain — all invisible to the caller.
- **Full observability** — Prometheus metrics on every request path
  (success, rate-limited, over-budget, error), visualized in a pre-built
  Grafana dashboard: request rate, latency percentiles, circuit breaker
  state, cost, and rejection rates.
- **Fully tested** — unit tests per component, integration tests against
  the real wired-together app, and a load test script for real throughput
  numbers.

## Quickstart

Requires [Docker Desktop](https://www.docker.com/products/docker-desktop/)
and [Ollama](https://ollama.com/download) (for a free local LLM backend).

```bash
# 1. Pull at least one local model
ollama pull mistral:7b
ollama pull llama3.1:8b

# 2. Bring up the full stack: gateway + Redis + Prometheus + Grafana
docker compose up -d --build

# 3. Send a request
curl -X POST http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model": "fast", "team_id": "team-test", "messages": [{"role": "user", "content": "Say hello in 5 words."}]}'

# 4. View the dashboard
open http://localhost:3000   # login: admin / admin
```

That's it — one command brings up the entire system, and Grafana already
has a working dashboard provisioned, no manual setup required.

## Results

Measured with `scripts/load_test.py` (see [docs/BUILD_LOG.md](docs/BUILD_LOG.md)
for full methodology):

| Scenario | Throughput | P50 | P95 | P99 |
|---|---|---|---|---|
| **Pure gateway overhead** (fake instant provider, isolates the gateway's own cost) | ~273 req/s | 88ms | 120ms | 145ms |
| **Real end-to-end** (local Mistral 7B on a laptop, real inference included) | ~0.4 req/s | 7.5s | 42s | 44s |

The gap between these two numbers is the story: the gateway itself adds
well under 150ms of overhead even at 30x concurrency — the real bottleneck
in the end-to-end number is local model inference speed, not the gateway.

**Resilience, demonstrated live:** simulated a provider outage by
redirecting Ollama traffic to an unreachable port. The gateway detected
the failure within its configured retry budget, opened the circuit
breaker (confirmed via `/v1/circuit-breakers`), started fast-failing
(skipping the known-bad target instead of retrying it) — then
automatically recovered once the provider came back, with zero manual
intervention.

## Project structure

```
llm-gateway/
├── app/
│   ├── core/          # rate limiter, budget tracker, circuit breaker,
│   │                    resilience orchestration, metrics, registry
│   ├── providers/      # Ollama + OpenAI adapters behind a shared interface
│   └── main.py         # FastAPI app wiring it all together
├── tests/              # unit tests per component + full-stack integration tests
├── scripts/            # load testing + overhead benchmarking tools
├── monitoring/          # Prometheus config + provisioned Grafana dashboard
├── docker-compose.yml   # full stack: gateway + Redis + Prometheus + Grafana
├── Dockerfile
└── docs/BUILD_LOG.md    # detailed phase-by-phase engineering log
```

## Design decisions worth asking about

A few choices in this project were deliberate and are worth digging into
in an interview — full reasoning for each is in
[docs/BUILD_LOG.md](docs/BUILD_LOG.md):

- Why a **token bucket** over a fixed-window rate limiter, and why the
  atomicity has to live in a **Lua script**, not Python.
- Why **retry** and **circuit breaker** solve genuinely different problems,
  and what happens without each.
- Why budget checks happen in **two phases** (pre-check, post-record)
  rather than one, and the tradeoff that creates.
- A **known limitation**, stated proactively: the circuit breaker's
  half-open state doesn't lock out concurrent trial requests — a real
  production version would need a mutex here.
- A **real bug** the integration test suite caught: a `Retry-After` header
  that was silently never being sent, due to a FastAPI quirk around
  headers on raised exceptions — full root-cause writeup in the build log.

## Running the tests

```bash
python -m venv venv && source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt

# All unit + integration tests (fully offline, no Docker/Ollama needed)
PYTHONPATH=. pytest tests/ -v
```

## What's not here (deliberately out of scope)

- Ollama itself is not containerized — running it in Docker with GPU
  passthrough and model persistence is its own project; the gateway
  reaches your host machine's Ollama installation instead.
- No authentication/authorization beyond the `team_id` field — a real
  deployment would put this behind proper API key validation.
- No active/background health checker polling providers on a timer —
  the circuit breaker is reactive (trips on real request failures) rather
  than proactive. Noted as a natural next step, not implemented here.
