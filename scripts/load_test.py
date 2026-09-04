"""
Load test for the LLM Gateway. Fires many concurrent requests at a REAL,
RUNNING gateway (not the in-process TestClient from test_integration.py)
and reports the numbers that actually matter for a resume bullet or a
portfolio README: throughput, latency percentiles under concurrency, and
error rate.

Usage:
    python scripts/load_test.py --requests 100 --concurrency 10
    python scripts/load_test.py --requests 500 --concurrency 25 --tier fast
    python scripts/load_test.py --url http://localhost:8000 --team team-test

Note on realistic numbers: against real Ollama models on a laptop, latency
will be dominated by actual model inference time (seconds), not gateway
overhead (milliseconds). To measure PURE gateway overhead — the number
you'd actually want to headline ("gateway adds <10ms overhead") — either
point this at a tier backed by a fast/cached provider, or temporarily
swap in a trivial fake provider for a dedicated overhead-only run.
"""
from __future__ import annotations

import argparse
import asyncio
import statistics
import time
from dataclasses import dataclass, field

import httpx


@dataclass
class RequestResult:
    status_code: int
    latency_ms: float
    error: str | None = None


@dataclass
class LoadTestReport:
    results: list[RequestResult] = field(default_factory=list)
    wall_clock_seconds: float = 0.0

    @property
    def total_requests(self) -> int:
        return len(self.results)

    @property
    def success_count(self) -> int:
        return sum(1 for r in self.results if r.status_code == 200)

    @property
    def error_count(self) -> int:
        return self.total_requests - self.success_count

    @property
    def throughput_rps(self) -> float:
        if self.wall_clock_seconds == 0:
            return 0.0
        return self.total_requests / self.wall_clock_seconds

    def latency_percentile(self, pct: float) -> float:
        successful = sorted(r.latency_ms for r in self.results if r.status_code == 200)
        if not successful:
            return 0.0
        idx = min(int(len(successful) * pct), len(successful) - 1)
        return successful[idx]

    def status_code_breakdown(self) -> dict[int, int]:
        breakdown: dict[int, int] = {}
        for r in self.results:
            breakdown[r.status_code] = breakdown.get(r.status_code, 0) + 1
        return breakdown

    def print_summary(self) -> None:
        print("\n" + "=" * 50)
        print("LOAD TEST RESULTS")
        print("=" * 50)
        print(f"Total requests:      {self.total_requests}")
        print(f"Wall clock time:     {self.wall_clock_seconds:.2f}s")
        print(f"Throughput:          {self.throughput_rps:.2f} req/s")
        print(f"Success:             {self.success_count} ({100 * self.success_count / max(1, self.total_requests):.1f}%)")
        print(f"Errors:              {self.error_count}")
        print()
        print("Latency (successful requests only):")
        print(f"  P50:               {self.latency_percentile(0.50):.1f} ms")
        print(f"  P95:               {self.latency_percentile(0.95):.1f} ms")
        print(f"  P99:               {self.latency_percentile(0.99):.1f} ms")
        print(f"  Max:               {max((r.latency_ms for r in self.results if r.status_code == 200), default=0):.1f} ms")
        print()
        print("Status code breakdown:")
        for code, count in sorted(self.status_code_breakdown().items()):
            print(f"  {code}: {count}")
        print("=" * 50)


async def _send_one(client: httpx.AsyncClient, url: str, payload: dict) -> RequestResult:
    start = time.perf_counter()
    try:
        resp = await client.post(url, json=payload, timeout=60.0)
        elapsed_ms = (time.perf_counter() - start) * 1000
        return RequestResult(status_code=resp.status_code, latency_ms=elapsed_ms)
    except Exception as e:
        elapsed_ms = (time.perf_counter() - start) * 1000
        return RequestResult(status_code=0, latency_ms=elapsed_ms, error=str(e))


async def run_load_test(
    base_url: str, total_requests: int, concurrency: int, team_id: str, tier: str
) -> LoadTestReport:
    url = f"{base_url}/v1/chat/completions"
    payload = {
        "model": tier,
        "team_id": team_id,
        "messages": [{"role": "user", "content": "Say hello in a few words."}],
    }

    semaphore = asyncio.Semaphore(concurrency)

    async def bounded_send(client: httpx.AsyncClient) -> RequestResult:
        async with semaphore:
            return await _send_one(client, url, payload)

    report = LoadTestReport()
    start = time.perf_counter()

    async with httpx.AsyncClient() as client:
        tasks = [bounded_send(client) for _ in range(total_requests)]
        report.results = await asyncio.gather(*tasks)

    report.wall_clock_seconds = time.perf_counter() - start
    return report


def main():
    parser = argparse.ArgumentParser(description="Load test the LLM Gateway")
    parser.add_argument("--url", default="http://localhost:8000", help="Gateway base URL")
    parser.add_argument("--requests", type=int, default=50, help="Total number of requests to send")
    parser.add_argument("--concurrency", type=int, default=10, help="Max concurrent in-flight requests")
    parser.add_argument("--team", default="team-test", help="team_id to send requests as")
    parser.add_argument("--tier", default="fast", help="Model tier to request")
    args = parser.parse_args()

    print(f"Load testing {args.url} — {args.requests} requests, concurrency={args.concurrency}, "
          f"team={args.team}, tier={args.tier}")
    print("NOTE: rate limiting and budget caps are REAL — if you exceed team-test's configured "
          "limits, you'll see 429s/402s in the results below. That's expected, not a bug; it's "
          "the gateway protecting itself exactly as designed.")

    report = asyncio.run(run_load_test(args.url, args.requests, args.concurrency, args.team, args.tier))
    report.print_summary()


if __name__ == "__main__":
    main()
