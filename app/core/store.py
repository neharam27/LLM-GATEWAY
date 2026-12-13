"""
Durable storage: request history, teams and API keys, in SQLite.

Why SQLite next to Redis and Prometheus? Each answers a different question.
Redis holds fast, short-lived counters for enforcement. Prometheus holds
aggregates, and can't tell you what happened to one particular request. This
holds one row per request, plus the config that must survive a restart.

Prompts and answers are deliberately NOT stored, only metadata about them.

SQLite calls block, so the async methods run them in a worker thread; a lock
serializes access to the single connection.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from app.core.teams import TeamConfig

logger = logging.getLogger("gateway.store")

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    seq                INTEGER PRIMARY KEY AUTOINCREMENT,
    id                 TEXT NOT NULL UNIQUE,
    created_at         REAL NOT NULL,
    team_id            TEXT NOT NULL,
    tier               TEXT NOT NULL,
    provider           TEXT,
    model              TEXT,
    outcome            TEXT NOT NULL,
    status_code        INTEGER NOT NULL,
    stream             INTEGER NOT NULL,
    latency_ms         REAL NOT NULL,
    first_token_ms     REAL,
    input_tokens       INTEGER NOT NULL,
    output_tokens      INTEGER NOT NULL,
    tokens_estimated   INTEGER NOT NULL,
    cost_usd           REAL NOT NULL,
    served_by_fallback INTEGER NOT NULL,
    error              TEXT,
    attempts           TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS requests_by_time ON requests (created_at);
CREATE INDEX IF NOT EXISTS requests_by_team ON requests (team_id, created_at);

CREATE TABLE IF NOT EXISTS teams (
    team_id             TEXT PRIMARY KEY,
    requests_per_minute INTEGER NOT NULL,
    burst_capacity      INTEGER NOT NULL,
    daily_budget_usd    REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS api_keys (
    id         TEXT PRIMARY KEY,
    team_id    TEXT NOT NULL REFERENCES teams (team_id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    prefix     TEXT NOT NULL,
    key_hash   TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL
);
"""

SCHEMA_VERSION = 1
PRUNE_EVERY = 1000  # inserts between retention sweeps

# window name -> (length, bucket size), in seconds. "today" is not a rolling
# window: it starts at midnight UTC, the same moment the daily budgets reset.
WINDOWS: dict[str, tuple[int, int]] = {
    "today": (86_400, 1800),
    "15m": (900, 30),
    "1h": (3600, 60),
    "24h": (86_400, 1800),
    "7d": (604_800, 21_600),
    "30d": (2_592_000, 86_400),
}


@dataclass
class RequestRecord:
    """One row of the request log."""
    id: str
    team_id: str
    tier: str
    created_at: float = field(default_factory=time.time)
    provider: str | None = None
    model: str | None = None
    # success | rate_limited | budget_exceeded | bad_request | error | cancelled
    outcome: str = "error"
    status_code: int = 500
    stream: bool = False
    latency_ms: float = 0.0
    first_token_ms: float | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    tokens_estimated: bool = False
    cost_usd: float = 0.0
    served_by_fallback: bool = False
    error: str | None = None
    attempts: list[dict[str, Any]] = field(default_factory=list)


_COLUMNS = list(RequestRecord.__dataclass_fields__)
_INSERT = f"INSERT INTO requests ({', '.join(_COLUMNS)}) VALUES ({', '.join('?' * len(_COLUMNS))})"


def _hash_key(key: str) -> str:
    # A plain fast hash is right here: keys are 256 random bits, so there is
    # nothing to brute-force, unlike a human-chosen password.
    return hashlib.sha256(key.encode()).hexdigest()


def _request_row(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item.pop("seq")
    item["attempts"] = json.loads(item["attempts"])
    for flag in ("stream", "served_by_fallback", "tokens_estimated"):
        item[flag] = bool(item[flag])
    return item


class Store:
    def __init__(self, path: str, retention_days: float = 30, seed_teams: dict[str, TeamConfig] | None = None):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.retention_seconds = retention_days * 86_400
        self._inserts = 0
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")    # readers don't block the writer
        self._db.execute("PRAGMA synchronous=NORMAL")  # safe with WAL, much faster
        self._db.execute("PRAGMA foreign_keys=ON")
        with self._db:
            is_new = self._db.execute("PRAGMA user_version").fetchone()[0] == 0
            self._db.executescript(SCHEMA)
            if is_new:
                # Only ever once, so a deleted starter team stays deleted.
                for team in (seed_teams or {}).values():
                    self._upsert_team(team)
                self._db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            self._prune()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    async def _run(self, fn, *args):
        def locked():
            with self._lock, self._db:  # `with db` commits, or rolls back on error
                return fn(*args)
        return await asyncio.to_thread(locked)

    # --- Request history -------------------------------------------------
    async def record_request(self, record: RequestRecord) -> None:
        """Never raises: losing a log line must not fail a request that worked."""
        try:
            await self._run(self._insert_request, record)
        except sqlite3.Error:
            logger.exception(f"could not save request {record.id} to history")

    def _insert_request(self, record: RequestRecord) -> None:
        values = asdict(record)
        values["attempts"] = json.dumps(values["attempts"])
        self._db.execute(_INSERT, [values[c] for c in _COLUMNS])
        self._inserts += 1
        if self._inserts % PRUNE_EVERY == 0:
            self._prune()

    def _prune(self) -> None:
        self._db.execute("DELETE FROM requests WHERE created_at < ?", (time.time() - self.retention_seconds,))

    async def get_request(self, request_id: str) -> dict[str, Any] | None:
        row = await self._run(
            lambda: self._db.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone()
        )
        return _request_row(row) if row else None

    async def list_requests(self, limit: int, cursor: int | None = None, **filters: Any) -> dict[str, Any]:
        """Newest first. Pages by cursor rather than offset, so rows arriving
        while someone scrolls don't shift or repeat what they see."""
        clauses, params = [], []
        for column, value in filters.items():
            if value is not None:
                clauses.append(f"{column} = ?")  # column names come from our code, never from input
                params.append(value)
        if cursor is not None:
            clauses.append("seq < ?")
            params.append(cursor)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = await self._run(lambda: self._db.execute(
            f"SELECT * FROM requests {where} ORDER BY seq DESC LIMIT ?", [*params, limit + 1]
        ).fetchall())
        page = rows[:limit]
        return {
            "items": [_request_row(r) for r in page],
            "next_cursor": page[-1]["seq"] if len(rows) > limit else None,
        }

    # --- Stats -----------------------------------------------------------
    async def stats(self, window: str, team_id: str | None = None) -> dict[str, Any]:
        return await self._run(self._stats, window, team_id)

    def _stats(self, window: str, team_id: str | None) -> dict[str, Any]:
        length, bucket = WINDOWS[window]
        now = time.time()
        # Align to bucket edges, so a chart's points don't shift on every poll.
        if window == "today":
            first_bucket = int(now // length) * length
        else:
            first_bucket = int(now // bucket) * bucket - length + bucket
        where, params = "created_at >= ?", [first_bucket]
        if team_id is not None:
            where += " AND team_id = ?"
            params.append(team_id)

        sums = """
            COUNT(*) AS requests,
            COALESCE(SUM(outcome = 'success'), 0) AS successes,
            COALESCE(SUM(outcome = 'error'), 0) AS errors,
            COALESCE(SUM(outcome = 'rate_limited'), 0) AS rate_limited,
            COALESCE(SUM(outcome = 'budget_exceeded'), 0) AS budget_exceeded,
            COALESCE(SUM(served_by_fallback), 0) AS fallbacks,
            COALESCE(SUM(input_tokens), 0) AS input_tokens,
            COALESCE(SUM(output_tokens), 0) AS output_tokens,
            COALESCE(SUM(cost_usd), 0.0) AS cost_usd,
            AVG(CASE WHEN outcome = 'success' THEN latency_ms END) AS avg_latency_ms
        """
        totals = dict(self._db.execute(f"SELECT {sums} FROM requests WHERE {where}", params).fetchone())
        totals.update(self._percentiles(where, params, totals["successes"]))

        by_bucket = {
            row["bucket"]: dict(row) for row in self._db.execute(
                f"SELECT CAST(created_at / {bucket} AS INTEGER) * {bucket} AS bucket, {sums} "
                f"FROM requests WHERE {where} GROUP BY bucket", params)
        }
        # Include the empty buckets: a gap in traffic should chart as zero.
        empty = {k: None if k == "avg_latency_ms" else 0 for k in totals if not k.startswith("p")}
        series = []
        for start in range(first_bucket, int(now) + 1, bucket):
            point = by_bucket.get(start, empty)
            series.append({"timestamp": start, **{k: point[k] for k in empty}})

        def grouped(columns: str, extra: str = "") -> list[dict[str, Any]]:
            return [dict(r) for r in self._db.execute(
                f"SELECT {columns}, {sums} FROM requests WHERE {where} {extra} "
                f"GROUP BY {columns} ORDER BY requests DESC LIMIT 50", params)]

        return {
            "window": window,
            "bucket_seconds": bucket,
            "totals": totals,
            "series": series,
            "by_model": grouped("provider, model", "AND model IS NOT NULL"),
            "by_team": grouped("team_id"),
        }

    def _percentiles(self, where: str, params: list, successes: int) -> dict[str, float | None]:
        result: dict[str, float | None] = {}
        for name, pct in (("p50_latency_ms", 0.50), ("p95_latency_ms", 0.95), ("p99_latency_ms", 0.99)):
            row = None
            if successes:
                row = self._db.execute(
                    f"SELECT latency_ms FROM requests WHERE {where} AND outcome = 'success' "
                    f"ORDER BY latency_ms LIMIT 1 OFFSET ?", [*params, min(int(successes * pct), successes - 1)]
                ).fetchone()
            result[name] = row[0] if row else None
        return result

    # --- Teams -----------------------------------------------------------
    def load_teams(self) -> dict[str, TeamConfig]:
        """Synchronous: called once at startup, before any request."""
        with self._lock:
            rows = self._db.execute("SELECT * FROM teams ORDER BY team_id").fetchall()
        return {r["team_id"]: TeamConfig(**dict(r)) for r in rows}

    async def save_team(self, team: TeamConfig) -> None:
        await self._run(self._upsert_team, team)

    def _upsert_team(self, team: TeamConfig) -> None:
        self._db.execute(
            "INSERT INTO teams VALUES (:team_id, :requests_per_minute, :burst_capacity, :daily_budget_usd) "
            "ON CONFLICT (team_id) DO UPDATE SET requests_per_minute = excluded.requests_per_minute, "
            "burst_capacity = excluded.burst_capacity, daily_budget_usd = excluded.daily_budget_usd",
            asdict(team),
        )

    async def delete_team(self, team_id: str) -> None:
        """Also revokes the team's API keys. Its request history is kept."""
        await self._run(lambda: self._db.execute("DELETE FROM teams WHERE team_id = ?", (team_id,)))

    # --- API keys --------------------------------------------------------
    async def create_key(self, team_id: str, name: str) -> dict[str, Any]:
        """The returned `key` is shown exactly once: only its hash is stored,
        so a leaked database doesn't leak working keys."""
        key = f"gw_{secrets.token_urlsafe(32)}"
        item = {
            "id": secrets.token_hex(8), "team_id": team_id, "name": name,
            "prefix": key[:8], "created_at": time.time(),
        }
        await self._run(lambda: self._db.execute(
            "INSERT INTO api_keys (id, team_id, name, prefix, created_at, key_hash) VALUES (?, ?, ?, ?, ?, ?)",
            [*item.values(), _hash_key(key)],
        ))
        return {**item, "key": key}

    async def list_keys(self, team_id: str) -> list[dict[str, Any]]:
        rows = await self._run(lambda: self._db.execute(
            "SELECT id, team_id, name, prefix, created_at FROM api_keys WHERE team_id = ? ORDER BY created_at DESC",
            (team_id,)).fetchall())
        return [dict(r) for r in rows]

    async def revoke_key(self, key_id: str) -> bool:
        cursor = await self._run(lambda: self._db.execute("DELETE FROM api_keys WHERE id = ?", (key_id,)))
        return cursor.rowcount > 0

    async def team_for_key(self, key: str) -> str | None:
        row = await self._run(lambda: self._db.execute(
            "SELECT team_id FROM api_keys WHERE key_hash = ?", (_hash_key(key),)).fetchone())
        return row[0] if row else None
