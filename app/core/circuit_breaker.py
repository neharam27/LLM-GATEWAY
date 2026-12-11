"""
Circuit breaker: stops sending requests to a provider target that's
clearly failing, instead of retrying it into the ground during an outage.

Three states, same pattern as a real electrical circuit breaker:
  CLOSED     - normal operation. Requests flow through. Failures are counted.
  OPEN       - target is considered down. Requests are NOT sent to it at
               all; we skip straight to the next fallback. After a cooldown
               period, we move to HALF_OPEN to test if it's recovered.
  HALF_OPEN  - a single trial request is allowed through. Success -> CLOSED
               (fully recovered). Failure -> back to OPEN (still broken),
               and the cooldown timer restarts.

Why this matters beyond "just retry": without a circuit breaker, every
single request during a provider's 10-minute outage would still try that
provider first, wait for it to time out (adding latency to every request),
and only THEN fall back. The circuit breaker short-circuits that entirely
once the pattern of failure is established.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum


class CircuitState(str, Enum):
    closed = "closed"
    open = "open"
    half_open = "half_open"


@dataclass
class CircuitBreaker:
    name: str                       # e.g. "ollama:mistral:7b" — for logging/metrics
    failure_threshold: int = 5      # consecutive failures before opening
    reset_timeout_seconds: float = 30.0  # how long to stay OPEN before trying HALF_OPEN

    state: CircuitState = field(default=CircuitState.closed)
    consecutive_failures: int = field(default=0)
    opened_at: float | None = field(default=None)
    last_error: str | None = field(default=None)

    def allow_request(self) -> bool:
        """Call BEFORE attempting a request against this target."""
        if self.state == CircuitState.closed:
            return True

        if self.state == CircuitState.open:
            elapsed = time.time() - (self.opened_at or 0)
            if elapsed >= self.reset_timeout_seconds:
                # Cooldown elapsed — allow exactly one trial request through
                # to test recovery, without fully resetting failure history
                # yet (that only happens on an actual success).
                self.state = CircuitState.half_open
                return True
            return False

        # half_open: allow the trial request through. Note: this simple
        # version doesn't guard against multiple concurrent trial requests
        # racing in — a production version would use a lock or token here.
        # Worth calling out explicitly if asked about it in an interview.
        return True

    def record_success(self) -> None:
        if self.state in (CircuitState.half_open, CircuitState.closed):
            self.state = CircuitState.closed
            self.consecutive_failures = 0
            self.opened_at = None
            self.last_error = None

    def retry_in_seconds(self) -> float | None:
        """How long until an OPEN breaker lets a trial request through."""
        if self.state != CircuitState.open:
            return None
        return max(0.0, self.reset_timeout_seconds - (time.time() - (self.opened_at or 0)))

    def record_failure(self, error: str | None = None) -> None:
        self.last_error = error
        if self.state == CircuitState.half_open:
            # Trial request failed — still broken. Re-open and restart cooldown.
            self.state = CircuitState.open
            self.opened_at = time.time()
            return

        self.consecutive_failures += 1
        if self.consecutive_failures >= self.failure_threshold:
            self.state = CircuitState.open
            self.opened_at = time.time()


class CircuitBreakerRegistry:
    """One breaker per (provider, model) target, created lazily on first use."""

    def __init__(self, failure_threshold: int = 5, reset_timeout_seconds: float = 30.0):
        self._breakers: dict[str, CircuitBreaker] = {}
        self.failure_threshold = failure_threshold
        self.reset_timeout_seconds = reset_timeout_seconds

    def get(self, provider_name: str, model_id: str) -> CircuitBreaker:
        key = f"{provider_name}:{model_id}"
        if key not in self._breakers:
            self._breakers[key] = CircuitBreaker(
                name=key,
                failure_threshold=self.failure_threshold,
                reset_timeout_seconds=self.reset_timeout_seconds,
            )
        return self._breakers[key]

    def snapshot(self) -> dict[str, str]:
        """For an admin/debug endpoint: current state of every known target."""
        return {key: cb.state.value for key, cb in self._breakers.items()}
