"""
Live provider health, cached briefly. Dashboards poll, often from several
tabs at once; the cache turns that into at most one probe per provider every
few seconds. This is for display only — routing decisions stay with the
circuit breakers, which react to real traffic.
"""
from __future__ import annotations

import asyncio
import time

from app.providers.base import LLMProvider


class HealthMonitor:
    def __init__(self, ttl_seconds: float = 10.0):
        self.ttl_seconds = ttl_seconds
        self._lock = asyncio.Lock()
        self._checked_at = 0.0
        self._results: dict[str, bool] = {}

    async def check(self, providers: dict[str, LLMProvider]) -> dict[str, bool]:
        async with self._lock:  # concurrent callers wait for one probe and share it
            stale = time.monotonic() - self._checked_at >= self.ttl_seconds
            if stale or self._results.keys() != providers.keys():
                names = list(providers)
                results = await asyncio.gather(*(providers[n].health_check() for n in names), return_exceptions=True)
                self._results = {n: r is True for n, r in zip(names, results)}
                self._checked_at = time.monotonic()
            return dict(self._results)
