# LLM Gateway: handoff

For the next developer or AI agent. It covers what is done, how the API behaves,
and what is left to build. Written 2026-12-11.

> **Update, 2026-12-11: everything below was built.** The outage endpoint, the
> dev server, the four-page React UI, the multi-stage Dockerfile and the README
> screenshots are done; see `docs/BUILD_LOG.md` (Phase 9) for what was built and
> what a real browser found. The sections below are kept as the original brief and
> as the API reference, which is still accurate. What is left is in
> [Still open](#still-open) at the end.

**Original job:** build the frontend described in [Remaining work](#remaining-work).
The backend it needed was finished, except one small endpoint (Phase 1).

## Start here

1. Run `git status`. At the time of writing, **all backend work from this round was
   uncommitted** on `main`, on top of commit `84f1698`. Don't discard, stash or
   reset it. Commit only when the user asks.
2. Read this file, then `README.md`. `docs/BUILD_LOG.md` (Phase 8) explains why
   things are the way they are.
3. Run the tests before changing anything. Expect **110 passed** (82 before the outage and UI-serving work).
4. Work through the phases in order. Each has a "Done when" list to check.

## The project

A FastAPI gateway in front of LLM providers (Ollama locally, OpenAI optionally).
Callers ask for a tier (`fast`, `balanced`, `best`), never a specific model. The
gateway handles rate limits, budgets, retries, circuit breakers and fallback. It is
a portfolio project, so the frontend should make that behaviour **visible**: the best
moment to show is a provider failing and traffic moving to the fallback by itself.

### Decisions already made

- Order: backend fixes, then the frontend. The user approved this.
- Frontend: React, with four pages (playground, live overview, request explorer,
  teams), plus a "simulate outage" button as the standout feature. This was
  proposed to the user, who hasn't objected or asked for changes.
- Prompts and answers are never stored. Don't add that without asking the user.

The specific libraries and layout below are recommendations, not user requirements.

## What is done

| Area | Where |
|---|---|
| Streaming (server-sent events) | `app/core/streaming.py` |
| Request history, teams, API keys (SQLite) | `app/core/store.py` |
| Admin and team API keys | `app/core/auth.py` |
| One place that records how each request ended | `app/core/tracker.py` |
| Live provider health, cached 10s | `app/core/health.py` |
| Retry, fallback, overall deadline | `app/core/resilience.py` |
| All endpoints | `app/main.py` |
| Tests | `tests/test_api.py`, `tests/test_providers_http.py`, and the older files |

Bugs fixed: wrong costs under concurrency; fallback skipped on dropped connections;
bad requests opening circuit breakers; unknown teams sharing one limit; Redis
failures hidden behind a plain 500; invalid input accepted; truncated Ollama answers
reported as complete; slow failures; and Ollama cold starts always timing out.

**Verified:** 82 tests pass. Plain chat, streaming, and a mid-stream disconnect were
run live against real Ollama.

**Not verified** (at the time of the first round; Docker and real Redis were verified later, see
"Still open" at the end): real OpenAI calls.

## Running it

The user's machine is Windows with PowerShell, Node 20.14, npm 10.7, Python 3.13, and
Ollama with `mistral:7b` and `llama3.1:8b`. There is no virtual environment in the
repo yet, and Docker Desktop is not always running.

```powershell
python -m venv venv
```
```powershell
venv\Scripts\pip install -r requirements.txt
```
```powershell
$env:PYTHONPATH="."; venv\Scripts\python -m pytest tests/ -q
```

Full stack, if Docker is running:

```powershell
docker compose up -d --build
```

Without Docker there is no Redis, and every chat request returns 503. Phase 0 adds a
dev server that avoids this.

**Watch out:** on Windows, the venv's `python.exe` starts a child process. Killing
only the parent leaves the server holding its port, and later tests then silently hit
old code. Stop the whole tree with `taskkill /T /F /PID <pid>`.

## API reference

Base URL `http://localhost:8000`. Interactive docs are at `/docs`. The examples below
are the real response shapes.

### Rules that apply everywhere

- **Auth:** `Authorization: Bearer <key>`. With `ADMIN_API_KEY` unset the gateway is
  open, and every caller counts as admin.
- **Timestamps** (`created_at`, `timestamp`) are Unix **seconds**. Multiply by 1000
  for a JavaScript `Date`.
- **Errors** are `{"detail": ...}`. `detail` is a string, **except for 422**, where it
  is an array of `{loc, msg, type}`. Handle both.
- **CORS** allows `http://localhost:5173` and `http://127.0.0.1:5173` by default.
  Readable headers: `X-Request-ID`, `X-RateLimit-Remaining`,
  `X-Budget-Remaining-USD` (not sent on streams), `Retry-After`.

| Status | Meaning | What the UI should do |
|---|---|---|
| 400 | Unknown tier, missing `team_id`, or the model rejected the request | Show `detail` |
| 401 | Key missing or wrong | Go to login |
| 402 | Daily budget used up (resets at midnight UTC) | Say so, link to the team |
| 403 | Not allowed with this key | Explain; don't retry |
| 409 | Creating a key while the gateway is open | Explain `ADMIN_API_KEY` |
| 422 | Invalid input | Show next to the field |
| 429 | Rate limited | Count down from `Retry-After` |
| 502 / 504 | Every provider failed / ran out of time | Link to the request's path |
| 503 | Redis is down | Show a banner across the app |

### `GET /v1/me`

```json
{"auth_required": true, "role": "admin", "team_id": null}
```

`role` is `admin` or `team`. Call this first: 200 without a key means the gateway is
open, so skip login; 401 means show login.

### `POST /v1/chat/completions`

```json
{"model": "fast", "team_id": "team-test", "stream": true,
 "temperature": 0.7, "max_tokens": 200,
 "messages": [{"role": "user", "content": "hi"}]}
```

`temperature` is 0 to 2. `max_tokens` is optional, minimum 1. Roles are `system`,
`user` and `assistant`. `team_id` is required for admins and optional with a team key.
The server keeps no conversation, so send the whole message history each time.

Without `stream`, the response is:

```json
{"id": "ollama-1796964238220", "request_id": "27f1174d...", "provider": "ollama",
 "model": "mistral:7b", "requested_tier": "fast", "content": "Hello world",
 "usage": {"input_tokens": 2, "output_tokens": 3}, "latency_ms": 812.4,
 "cost_usd": 0.0, "finish_reason": "stop", "served_by_fallback": false}
```

Use `request_id` for lookups, not `id`. `finish_reason` of `length` means the answer
was cut off by `max_tokens`.

With `"stream": true`, a 200 response is server-sent events separated by blank lines:

```
event: start
data: {"request_id": "...", "requested_tier": "fast", "provider": "ollama", "model": "mistral:7b", "served_by_fallback": false}

event: delta
data: {"content": "Hello "}

event: done
data: {same fields as the non-streaming response, without "content"}
```

- `event: error` with `{"detail": "..."}` replaces `done` if the stream breaks midway.
  Keep the partial text on screen and mark it as interrupted.
- Failures before the first token are ordinary HTTP errors, not events. Check
  `response.ok` before reading the stream.
- **`EventSource` won't work:** it can't POST or send headers. Use `fetch` and read
  `response.body`. A network chunk can end in the middle of an event or of a UTF-8
  character, so buffer until a blank line and use `TextDecoder` with `{stream: true}`.
- Aborting the `fetch` stops generation on the server. Use that for the Stop button.

### `GET /v1/models`

```json
{"fast": {"primary": {"provider": "ollama", "model": "mistral:7b"},
          "fallbacks": [{"provider": "ollama", "model": "llama3.1:8b"}]}}
```

### `GET /v1/providers`

```json
{"providers": [{"name": "ollama", "reachable": true}],
 "targets": [{"provider": "ollama", "model": "mistral:7b", "tiers": ["fast"],
   "circuit": "open", "consecutive_failures": 3, "failure_threshold": 3,
   "retry_in_seconds": 17.2, "last_error": "HTTP 503: down"}]}
```

`circuit` is `closed` (healthy), `open` (being skipped) or `half_open` (testing).
A circuit only leaves `open` when a **request** arrives after the cooldown. So
`open` with `retry_in_seconds: 0` means "will be retried on the next request", and the
UI should say that rather than show a stuck countdown.

### `GET /v1/requests`

Query: `limit` (1 to 200, default 50), `cursor`, `team_id`, `outcome`, `tier`,
`provider`, `model`, `served_by_fallback`. Newest first. Returns
`{"items": [...], "next_cursor": 123}`, where `next_cursor` is null on the last page.

`GET /v1/requests/{id}` returns one item:

```json
{"id": "27f1174d...", "created_at": 1796964238.22, "team_id": "team-test", "tier": "fast",
 "provider": "ollama", "model": "llama3.1:8b", "outcome": "success", "status_code": 200,
 "stream": true, "latency_ms": 2310.5, "first_token_ms": 640.1,
 "input_tokens": 12, "output_tokens": 48, "tokens_estimated": false, "cost_usd": 0.0,
 "served_by_fallback": true, "error": null,
 "attempts": [
   {"provider": "ollama", "model": "mistral:7b", "outcome": "failed", "duration_ms": 31.2, "error": "HTTP 503: down"},
   {"provider": "ollama", "model": "llama3.1:8b", "outcome": "success", "duration_ms": 640.0, "error": null}]}
```

- Request `outcome`: `success`, `rate_limited`, `budget_exceeded`, `bad_request`,
  `error`, `cancelled` (the caller hung up).
- Attempt `outcome`: `success`, `failed`, `skipped` (circuit was open).
- `provider` and `model` are null and `attempts` is empty when a request was rejected
  before reaching a model.
- For streams, the successful attempt's `duration_ms` is the time to the first token.

### `GET /v1/stats?window=1h`

Windows: `15m`, `1h`, `24h`, `7d`. Optional `team_id`. Returns `window`,
`bucket_seconds`, and:

- `totals`: `requests`, `successes`, `errors`, `rate_limited`, `budget_exceeded`,
  `fallbacks`, `input_tokens`, `output_tokens`, `cost_usd`, `avg_latency_ms`, and
  `p50_latency_ms` / `p95_latency_ms` / `p99_latency_ms`
- `series`: the same fields per time bucket, plus `timestamp` (bucket start), without
  percentiles. Empty buckets are included as zeros.
- `by_model` and `by_team`: the same fields per group, without percentiles

Latency fields are **null** when nothing succeeded. Draw that as a gap, not zero.
`bad_request` and `cancelled` count towards `requests` but have no field of their own.

### Teams and keys

`GET /v1/teams` returns a list of these; `GET /v1/teams/{id}` returns one:

```json
{"team_id": "team-test", "requests_per_minute": 10, "burst_capacity": 15, "daily_budget_usd": 5.0,
 "usage": {"spent_today_usd": 1.2, "budget_remaining_usd": 3.8, "budget_warning": false,
           "over_budget": false, "requests_available_now": 13}}
```

| Admin only | Body | Returns |
|---|---|---|
| `PUT /v1/teams/{id}` (create or update) | `requests_per_minute` ≥ 1, `burst_capacity` ≥ 1, `daily_budget_usd` ≥ 0, all required | The team |
| `DELETE /v1/teams/{id}` | | 204. Also revokes the team's keys; history is kept |
| `GET /v1/teams/{id}/keys` | | List of `{id, team_id, name, prefix, created_at}` |
| `POST /v1/teams/{id}/keys` | `{"name": "ci"}` | 201, with the same fields plus `key` |
| `DELETE /v1/keys/{key_id}` | | 204 |

The full `key` is returned **once** and can't be fetched again. Team ids are 1 to 64
letters, digits, `_`, `.` or `-`, starting with a letter or digit. A budget of 0 blocks
the team. `PUT` overwrites an existing team, so check for duplicates when creating.

Team keys see only their own team in every endpoint, and get 403 for the admin ones.

## Remaining work

### Phase 0: dev setup

1. Add `scripts/dev_server.py`: the real gateway with real Ollama, but with
   `fakeredis` (already in `requirements.txt`) so it runs without Docker. Follow the
   pattern in `scripts/overhead_benchmark_server.py`: replace
   `gateway.redis_client`, `gateway.rate_limiter` and `gateway.budget_tracker`, then run
   uvicorn on `127.0.0.1:8000`. Keep the normal database path.
2. Create `frontend/` with Vite, React and TypeScript in strict mode.

Recommended: Tailwind CSS, TanStack Query (polling and caching), React Router,
Recharts, and Vitest with Testing Library. **Node is 20.14, so use Vite 6.** Vite 7
needs Node 20.19 or later. Check `engines` if another package complains, and don't
upgrade the user's Node without asking.

Add `frontend/node_modules/` and `frontend/dist/` to both `.gitignore` and
`.dockerignore`.

**Done when:** both servers start, and the page shows the result of `/v1/me`.

### Phase 1: the simulate-outage endpoint

The only backend work left. Suggested design:

- `POST /v1/simulated-outages` with `{provider, model, duration_seconds}` (1 to 300),
  and `DELETE /v1/simulated-outages` to end them all. Admin only.
- Off unless `ENABLE_OUTAGE_SIMULATION=true`; return 404 when off. Add the flag
  to the compose file and the README settings table.
- Hold active outages in memory with an expiry, so a forgotten one ends by itself.
- Inside `_run_chain` in `app/core/resilience.py`, just before the provider is called,
  raise `ProviderError(..., "simulated outage", retryable=False, status_code=503)` for
  an affected target. Doing it there exercises the real breaker and fallback code for
  both plain and streamed requests.
- Reject targets that no tier uses.
- Add `simulation_enabled`, and `simulated_outage_ends_in_seconds` per target, to
  `/v1/providers`, so the UI can hide the button and show a countdown.

**Done when:** tests cover fallback during an outage, the breaker opening after 3
failures, recovery after expiry, the admin check, and the disabled state.

### Phase 2: app shell and login

- Typed API client in one file: auth header, both error formats, 401 handling.
- Login by pasting a key, skipped when the gateway is open. Keep the key in
  `sessionStorage`, never in a URL or a log. Include sign-out.
- Navigation, light and dark themes, and a banner for "gateway unreachable" and 503.
- Clearly show "open mode" when `auth_required` is false.
- Hide admin actions from team keys. The server enforces this anyway.

**Done when:** login works for an open gateway, an admin key, a team key and a wrong key.

### Phase 3: playground

- Streaming chat with tier, team (admin only), temperature and max-token controls.
- Stop button, and clear conversation.
- Under each answer: model, whether a fallback served it, time to first token, total
  time, tokens, cost, and a link to the request's details.
- Render Markdown safely: model output is untrusted, so no raw HTML.
- After about 5 seconds with no token, say the model may still be loading. A cold
  start took 32 to 55 seconds on this laptop.

**Done when:** normal, stopped, interrupted, rate-limited and all-providers-down cases
each look right.

### Phase 4: live overview

- Headline numbers: requests, success rate, p95 latency, cost, fallbacks. A window picker.
- Charts: traffic by outcome, and average latency over time.
- Provider cards: health, circuit state, countdown, last error.
- The **simulate outage** control, next to a small "send test traffic" button.
- Poll about every 5 seconds, and pause while the tab is hidden.

Two traps for the outage demo. First, circuits only change when requests arrive, which is
why the test-traffic button matters. Second, `team-test` allows only 10 requests a minute
with a burst of 15, so a demo can hit 429s instead of showing the fallback. Pace the
traffic or use a team with higher limits; don't quietly raise `team-test`'s limits.

Also, both local tiers fall back to the other Ollama model, and swapping models on this
laptop can take close to a minute. Warm up both models before a demo.

**Done when:** you can trigger an outage, watch the circuit open and traffic move to the
fallback, then watch it recover, without touching a terminal.

### Phase 5: request explorer

- Table with filters for outcome, tier, team and fallback. Keep filters in the URL.
- "Load more" using `next_cursor`. Polling must not disturb rows already loaded.
- Detail view at `/requests/:id` with the attempts drawn as a path: failed, skipped,
  served, each with its duration and error.

**Done when:** a fallback request is understandable at a glance to someone new to the
project.

### Phase 6: teams

- List with budget and rate-limit usage bars, and a warning state at 80%.
- Create, edit and delete teams. Confirm deletion, and say that it revokes keys.
- Create keys (shown once, with a copy button), list and revoke them.
- In open mode, explain why keys can't be created instead of showing a raw 409.

**Done when:** a key made in the UI can log in, and sees only its own team.

### Phase 7: finish

- Serve the built frontend from FastAPI on the same origin, using a multi-stage
  Dockerfile (Node build, then Python). Page refreshes on routes like `/requests/abc`
  must work, while unknown `/v1/...` paths must still return JSON 404s.
- Run the whole Docker stack with real Redis and check that teams and history survive
  `docker compose down` and `up`. (Done on 2026-12-11; see "Still open".)
- Update the README with screenshots. Re-measure its "273 req/s" figure: this machine
  gave only 60 to 80, both before and after the recent changes.
- Optional: GitHub Actions running both test suites; pinned dependency versions; an
  "estimated savings compared with GPT-4o" figure, since Ollama's cost is always $0.

**Done when:** `docker compose up -d --build` gives a working UI at one address.

## Quality bar

- Every view handles loading, empty, error and no-permission states.
- Never show status by colour alone; add a label or icon.
- Works by keyboard, at phone width, and in both themes.
- Aim for a calm, precise operations tool. Avoid generic purple gradients, oversized
  cards and decorative charts.
- Round for reading (`1.4s`, `$0.0021`), not raw floats.
- Test the stream parser properly: events split across chunks, split UTF-8, errors midway.
- Try each page in a real browser against the real backend, not only in unit tests. The
  worst bug of the last round passed every mocked test.

## Don't break these

- The module-level names in `app/main.py` (`store`, `registry`, `rate_limiter`, ...).
  Tests swap them for fakes.
- `tests/conftest.py` must set its variables before `app.main` is imported, because the
  database opens at import time.
- Once the first token is sent, a stream must never switch models.
- When Redis is down, requests are refused. Letting them through would mean unlimited
  spending.
- Team keys take their team from the key, never from the request body.
- Run one gateway process only. Breakers and the team cache live in memory.
- `/metrics` needs no key and includes team names and spending. Don't use it from the UI.
- Docker ports are bound to `127.0.0.1` on purpose.

## Out of scope

These are known and were deliberately left alone: the response format isn't
OpenAI-compatible, although a comment in `app/core/schemas.py` suggests it is; a
half-open circuit lets several test requests through at once; and a team can slightly
overshoot its budget with simultaneous requests.

## Still open

- **Docker: verified on 2026-12-11** (after an earlier engine hang that went away).
  `docker compose up -d --build` serves the UI and API on http://localhost:8000
  against real Redis; a team and a request survived `docker compose down` then `up`
  (named volume `gateway-data`; `down -v` would delete it). A real `docker stop` of
  the Redis container showed the "Redis is down" banner and a 503 in chat, and the
  page repaired itself when Redis came back. Outage simulation is off in compose
  unless `ENABLE_OUTAGE_SIMULATION=true` is set.
- Test records from that run (teams `demo-*` and `persist-check` were deleted, but
  about 90 request-history rows for them and for `team-free-tier` and `team-test`
  remain in the Docker volume's `gateway.db`). Harmless; delete them in SQLite if
  you want a clean history.
- Not exercised: real OpenAI calls, and a real multi-day Redis. Everything else
  was run for real against Ollama.
- The Phase 7 extras are done: `.github/workflows/ci.yml` (backend tests, frontend
  type-check/lint/tests/build, Docker build; **written but never run**, since there is
  no GitHub remote here), pinned `requirements.txt`, and the "estimated savings" line
  on the Overview's Cost tile (`estimated_savings` in `/v1/stats`; the GPT-4o prices
  are an assumption, set by `REFERENCE_*` env vars).
