"""
Simulated outages, for demos. An admin can make a model "fail" for a while and
watch the real circuit breaker open and traffic move to the fallback. The
failure is raised inside the resilience layer, just before the provider would
be called, so every real code path (retries, breakers, fallback, request log)
runs exactly as it would in a genuine outage.

State is in memory and every outage expires by itself, so a forgotten one
can't take a model down for long.
"""
from __future__ import annotations

import time

from app.core.schemas import ProviderError

MAX_DURATION_SECONDS = 300
SIMULATED_ERROR = "simulated outage"


class OutageSimulator:
    def __init__(self, enabled: bool = False):
        self.enabled = enabled
        self._until: dict[tuple[str, str], float] = {}  # (provider, model) -> time.monotonic() deadline

    def start(self, provider: str, model: str, duration_seconds: float) -> None:
        self._until[(provider, model)] = time.monotonic() + duration_seconds

    def clear(self) -> int:
        """End every outage. Returns how many were active."""
        count = len(self.active())
        self._until.clear()
        return count

    def ends_in(self, provider: str, model: str) -> float | None:
        """Seconds left on this target's outage, or None if it has none."""
        until = self._until.get((provider, model))
        if until is None:
            return None
        left = until - time.monotonic()
        if left <= 0:
            del self._until[(provider, model)]
            return None
        return left

    def active(self) -> dict[tuple[str, str], float]:
        return {key: left for key in list(self._until) if (left := self.ends_in(*key)) is not None}

    def check(self, provider: str, model: str) -> None:
        """Raise the error a dead model would, if this one is meant to be down."""
        if self.enabled and self.ends_in(provider, model) is not None:
            raise ProviderError(provider, SIMULATED_ERROR, retryable=False, status_code=503)
