"""
Per-team configuration. The durable copy lives in SQLite (app/core/store.py)
and is edited through /v1/teams; TEAM_CONFIGS is the in-memory copy that the
request path reads, so enforcing limits never costs a database query.

The teams listed here are only the starting set for a brand-new database.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class TeamConfig:
    team_id: str
    requests_per_minute: int      # sustained rate; bucket capacity == this
    burst_capacity: int            # max requests allowed in an instant burst
    daily_budget_usd: float        # hard cap on spend per day


# Demo teams. "team-test" matches what we've been using in curl commands.
TEAM_CONFIGS: dict[str, TeamConfig] = {
    "team-test": TeamConfig(
        team_id="team-test",
        requests_per_minute=10,
        burst_capacity=15,
        daily_budget_usd=5.00,
    ),
    "team-free-tier": TeamConfig(
        team_id="team-free-tier",
        requests_per_minute=3,
        burst_capacity=5,
        daily_budget_usd=0.50,
    ),
}

# Unknown teams get these conservative limits rather than being rejected
# outright — a real gateway usually wants to fail safe-but-usable, not
# hard-block traffic from a team that just wasn't provisioned yet.
DEFAULT_LIMITS = {"requests_per_minute": 5, "burst_capacity": 5, "daily_budget_usd": 1.00}


def get_team_config(team_id: str) -> TeamConfig:
    # An unknown team keeps its own id, so each one has its own bucket and
    # budget instead of all of them draining a single shared allowance.
    return TEAM_CONFIGS.get(team_id) or TeamConfig(team_id=team_id, **DEFAULT_LIMITS)


def metrics_label(team_id: str) -> str:
    """Team ids can be caller-supplied, and every distinct label value is a new
    Prometheus time series, so unknown teams share one label."""
    return team_id if team_id in TEAM_CONFIGS else "unregistered"
