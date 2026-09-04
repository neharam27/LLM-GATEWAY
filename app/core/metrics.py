"""
Prometheus metrics for the gateway. Each metric answers a specific
operational question you'd actually ask at 2am during an incident:

  - "How many requests are we serving, and how many are failing?"
      -> REQUEST_COUNT (a Counter, labeled by outcome)
  - "Is latency creeping up?"
      -> REQUEST_LATENCY (a Histogram — lets you compute P50/P95/P99 later)
  - "How much are we spending, and on what?"
      -> COST_TOTAL (a Counter, labeled by team + provider)
  - "Are teams actually hitting their limits, and how often?"
      -> RATE_LIMIT_REJECTIONS, BUDGET_REJECTIONS (Counters)
  - "Which provider targets are currently unhealthy?"
      -> CIRCUIT_BREAKER_STATE (a Gauge — can go up AND down, unlike a Counter)

Why a Counter vs a Gauge vs a Histogram matters (interview-relevant):
  - Counter: only ever increases (total requests served). Prometheus computes
    rates from it (requests/sec) by looking at the slope over time.
  - Gauge: can go up or down (circuit breaker state, current queue depth).
    You read its current value directly, not a rate.
  - Histogram: buckets observations (e.g. latency) so Prometheus can later
    calculate percentiles (P95, P99) — a single average would hide outliers.
"""
from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

REQUEST_COUNT = Counter(
    "gateway_requests_total",
    "Total chat completion requests processed",
    ["team_id", "tier", "provider", "model", "outcome"],  # outcome: success|error
)

REQUEST_LATENCY_SECONDS = Histogram(
    "gateway_request_latency_seconds",
    "End-to-end latency of chat completion requests, from gateway receipt to response",
    ["team_id", "tier", "provider"],
    # Buckets tuned for LLM latency (seconds) — a web-request default histogram
    # (buckets up to ~10s) would bucket almost everything into the last bucket
    # and be useless for distinguishing a 2s response from a 20s one.
    buckets=(0.25, 0.5, 1, 2, 5, 10, 20, 30, 60),
)

COST_TOTAL_USD = Counter(
    "gateway_cost_usd_total",
    "Cumulative cost in USD of completed requests",
    ["team_id", "provider", "model"],
)

RATE_LIMIT_REJECTIONS = Counter(
    "gateway_rate_limit_rejections_total",
    "Requests rejected due to per-team rate limiting",
    ["team_id"],
)

BUDGET_REJECTIONS = Counter(
    "gateway_budget_rejections_total",
    "Requests rejected due to a team exceeding its daily budget",
    ["team_id"],
)

CIRCUIT_BREAKER_STATE = Gauge(
    "gateway_circuit_breaker_state",
    "Current circuit breaker state per target: 0=closed, 1=half_open, 2=open",
    ["target"],  # e.g. "ollama:mistral:7b"
)

FALLBACK_SERVED_COUNT = Counter(
    "gateway_fallback_served_total",
    "Requests that were served by a fallback target rather than the primary",
    ["team_id", "tier"],
)

_STATE_TO_GAUGE_VALUE = {"closed": 0, "half_open": 1, "open": 2}


def set_circuit_breaker_gauge(target: str, state: str) -> None:
    CIRCUIT_BREAKER_STATE.labels(target=target).set(_STATE_TO_GAUGE_VALUE.get(state, -1))
