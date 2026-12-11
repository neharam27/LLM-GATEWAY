"""
Development server: the real gateway talking to real Ollama, with an in-memory
fake Redis so it runs without Docker. Rate limits and budgets reset whenever it
restarts; history, teams and keys use the normal database.

    venv\Scripts\python scripts\dev_server.py

Environment (optional): ADMIN_API_KEY to try the login screen, PORT (default 8000).
Outage simulation is switched on here so the Live overview's demo button works.
"""
import os

os.environ.setdefault("ENABLE_OUTAGE_SIMULATION", "true")

import fakeredis.aioredis
import uvicorn

import app.main as gateway
from app.core.budget import BudgetTracker
from app.core.rate_limiter import TokenBucketRateLimiter

fake_redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
gateway.redis_client = fake_redis
gateway.rate_limiter = TokenBucketRateLimiter(fake_redis)
gateway.budget_tracker = BudgetTracker(fake_redis)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    print(f"Dev gateway on http://127.0.0.1:{port}  (fake Redis, real Ollama, outage simulation on)")
    uvicorn.run(gateway.app, host="127.0.0.1", port=port, log_level="info")
