"""Runs before any test module imports app.main, which opens its database and
reads its settings at import time. Keeps tests off your real data and keys."""
import os

os.environ["GATEWAY_DB_PATH"] = ":memory:"
for name in ("ADMIN_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "OPENAI_MODEL", "GEMINI_MODEL", "CORS_ORIGINS"):
    os.environ.pop(name, None)
