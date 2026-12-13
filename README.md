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
                              │ Ollama │   │ OpenAI  │   │ Gemini  │
                              │ (local,│   │ (paid,  │   │ (paid,  │
                              │  free) │   │ optional)│  │ backup) │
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
- **Streaming** — `"stream": true` returns the answer as it is generated.
  Retries and fallback still apply until the first token; after that, a
  failure is reported rather than splicing two models' answers together.
- **Request history and stats** — every request is logged to SQLite with its
  full path through the fallback chain, ready for a dashboard. Prompts and
  answers are never stored.
- **API keys** — optional admin and per-team keys. A team key fixes which team
  is billed, so no one can spend another team's budget.
- **Full observability** — Prometheus metrics on every request path
  (success, rate-limited, over-budget, error), visualized in a pre-built
  Grafana dashboard: request rate, latency percentiles, circuit breaker
  state, cost, and rejection rates.
- **Fully tested** — unit tests per component, integration tests against
  the real wired-together app, and a load test script for real throughput
  numbers.

## The web UI

The gateway serves its own interface at the same address as the API.

### Demo video

[![Demo: breaking a model on purpose and watching the gateway fail over](docs/demo-preview.gif)](docs/demo.mp4)

Click the preview to watch the full walkthrough ([`docs/demo.mp4`](docs/demo.mp4), 2 min 47 s, 3 MB):
signing in, chatting with a streamed answer, creating teams and API keys, hitting a rate limit
(429) and a zero budget (402), breaking a model on purpose and watching traffic move to the
fallback and back, then reading a request's path in the history. It was recorded against the
real gateway talking to a local Ollama; the waits for model loading are sped up.

The pages are **Overview**, **Playground** (streaming chat), **Requests** (every call and the path it took),
**Spend** (today, 7 or 30 days, by team and by model) and **Teams** (limits, budgets and API keys).

![Overview: traffic served by a fallback model during an outage](docs/screenshots/overview.jpg)

**Overview** is the one to open first. Break a model with **Simulate outage**,
send some test traffic, and watch the circuit breaker open and requests move to
the fallback with no one touching a terminal. When the outage ends, the first
request after the cooldown closes the circuit again.

![Provider cards and the failure demo](docs/screenshots/outage-demo.jpg)

**Playground** streams answers and shows, under each one, which model served it,
whether that was a fallback, and what it cost. **Requests** lists every request
(filterable, and the filters live in the URL), and each one has a page that draws
the path it took through the fallback chain.

![A streamed answer served by the fallback model](docs/screenshots/playground.jpg)

![The path a request took: the first model failed, the second served](docs/screenshots/request-detail.jpg)

**Teams** manages limits and API keys, with warnings at 80% of a budget or burst.
A new key is shown once.

The simulate-outage button is off unless `ENABLE_OUTAGE_SIMULATION=true`
(the dev server turns it on). It is admin-only and every outage expires by itself.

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

# 4. Open the web UI
open http://localhost:8000

# 5. View the Grafana dashboard
open http://localhost:3000   # login: admin / admin
```

That's it — one command brings up the entire system, and Grafana already
has a working dashboard provisioned, no manual setup required.

## API

Interactive docs are at http://localhost:8000/docs.

| Endpoint | Purpose |
|---|---|
| `POST /v1/chat/completions` | Send a chat request to a tier, optionally streamed |
| `GET /v1/me` | Is a key required, and what can this one do? |
| `GET /v1/models` | Tiers and what they route to |
| `GET /v1/providers` | Live provider health, and circuit breaker detail per model |
| `GET /v1/requests`, `/v1/requests/{id}` | History (filterable, paged) and one request's full path |
| `GET /v1/stats?window=today\|15m\|1h\|24h\|7d\|30d` | Totals, percentiles, time series, per-model and per-team breakdowns |
| `GET/PUT/DELETE /v1/teams/{id}` | Limits and current usage |
| `GET/POST /v1/teams/{id}/keys`, `DELETE /v1/keys/{id}` | Team API keys |
| `POST/DELETE /v1/simulated-outages` | Admin only, and only when `ENABLE_OUTAGE_SIMULATION=true`: make a model fail for a while |
| `GET /health`, `/metrics` | For machines: readiness (503 if Redis is down) and Prometheus |

A streamed answer is a series of server-sent events: `start` (who is
answering), `delta` (text, repeated), then `done` (usage, cost, latency) or
`error`. Anything that fails before the first token is a normal HTTP error.

### Access control

By default the gateway is **open**: no keys, and callers name their own
`team_id`. That is only suitable for a demo on your own machine. To lock it:

```bash
export ADMIN_API_KEY=$(python -c "import secrets; print(secrets.token_urlsafe(32))")
docker compose up -d
```

Every `/v1` endpoint then needs `Authorization: Bearer <key>`. Use the admin
key to create team keys, which can only send requests and read data for their
own team. `/metrics` stays open so Prometheus can scrape it, and it includes
team names and spend, so block it at your proxy if you expose the gateway.

### OpenAI, with Gemini as the backup

The `best` tier tries OpenAI, then Gemini, then the local `llama3.1:8b`. A provider
with no key is left out. To turn it on, copy `.env.example` to `.env`, add your keys
and run `docker compose up -d`. These calls cost real money, so set `ADMIN_API_KEY`
too. The other tiers stay local.

The adapters are tested against a mocked API, not yet with real keys.

### Settings

| Variable | Default | |
|---|---|---|
| `ADMIN_API_KEY` | unset (open) | At least 16 characters |
| `OPENAI_API_KEY` | unset | Adds OpenAI as the primary for `best` |
| `GEMINI_API_KEY` | unset | Adds Google Gemini as the backup for `best` |
| `OPENAI_MODEL` / `GEMINI_MODEL` | `gpt-6-luna` / `gemini-3.8-flash` | Which model each uses. Only models with a listed price are accepted, so budgets stay accurate |
| `ENABLE_OUTAGE_SIMULATION` | unset (off) | Lets an admin break a model on purpose, for demos |
| `REFERENCE_MODEL`, `REFERENCE_INPUT_PER_M`, `REFERENCE_OUTPUT_PER_M` | `GPT-4o`, `2.50`, `10.00` | The price behind the "estimated savings" on the Overview and in `/v1/stats`. An assumption (USD per million tokens), so set it to whatever you compare against |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Web pages allowed to call the API |
| `GATEWAY_DB_PATH` | `data/gateway.db` | History, teams and keys |
| `HISTORY_RETENTION_DAYS` | `30` | |
| `OLLAMA_TIMEOUT_SECONDS` / `OPENAI_TIMEOUT_SECONDS` | `90` / `30` | Longest silence tolerated (the second one covers both cloud providers). Ollama's is long because loading a model can take a minute |
| `REQUEST_DEADLINE_SECONDS` | `120` | Limit on the whole request, retries and fallbacks included |

## Results

Measured with `scripts/load_test.py` (see [docs/BUILD_LOG.md](docs/BUILD_LOG.md)
for full methodology):

| Scenario | Throughput | P50 | P95 | P99 |
|---|---|---|---|---|
| **Gateway overhead, one request at a time** (fake instant provider) | ~69 req/s | 8ms | 13ms | 21ms |
| **Gateway under load, 5 concurrent** (same fake provider) | ~84 req/s | 37ms | 80ms | 333ms |
| **Gateway under load, 30 concurrent** (same fake provider) | ~60 req/s | 370ms | 1.1s | 1.5s |
| **Real end-to-end** (local Mistral 7B on a laptop, real inference included) | ~0.4 req/s | 7.5s | 42s | 44s |

How to read these: the gateway adds roughly **8ms to a request** when it isn't busy.
It is a single Python process, and on the Windows laptop these were measured on (with
the load generator on the same machine) it tops out at about 60 to 85 requests a
second. Past that, requests queue, which is why latency climbs with concurrency while
throughput doesn't. Real inference takes seconds, so at realistic LLM traffic the
gateway is never the bottleneck. The model is. An earlier version of this table
claimed 273 req/s; that did not reproduce here, before or after the recent changes,
and has been replaced with what was measured.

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
│   ├── providers/      # Ollama, OpenAI and Gemini adapters behind a shared interface
│   └── main.py         # FastAPI app wiring it all together
├── frontend/           # the web UI (React + TypeScript); see frontend/README.md
├── tests/              # unit tests per component + full-stack integration tests
├── scripts/            # dev server (no Docker needed), load testing, overhead benchmark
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

## Developing

You don't need Docker to work on the code. This runs the real gateway against real
Ollama, with an in-memory fake Redis:

```bash
python -m venv venv && venv\Scripts\python -m pip install -r requirements.txt   # once
venv\Scripts\python scripts\dev_server.py                            # API on :8000
cd frontend && npm install && npm run dev                              # UI on :5173
```

The UI's dev server proxies the API, so there is nothing to configure. Node 20.14 or
later is enough (the project uses Vite 6 for that reason).

## Running the tests

```bash
python -m venv venv && source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt

# All unit + integration tests (fully offline, no Docker/Ollama needed)
PYTHONPATH=. pytest tests/ -v

# The web UI's tests
cd frontend && npm test
```

## What's not here (deliberately out of scope)

- Ollama itself is not containerized — running it in Docker with GPU
  passthrough and model persistence is its own project; the gateway
  reaches your host machine's Ollama installation instead.
- Running several gateway processes at once. Circuit breakers and the team
  cache live in memory, and history is in SQLite, so this is a one-process
  design; scaling out would move those to Redis and Postgres.
- Routing on active health checks. `/v1/providers` probes providers for
  display, but
  the circuit breaker is reactive (trips on real request failures) rather
  than proactive. Noted as a natural next step, not implemented here.
