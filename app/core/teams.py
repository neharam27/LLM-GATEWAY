"""
Per-team configuration. In a real system this would live in Postgres with
an admin API to edit it (that's basically Project 9's registry pattern
applied to teams instead of prompts). For the gateway, a simple in-memory
dict is enough to prove the enforcement logic works — swapping this for a
database later doesn't change anything downstream.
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

# Unknown teams get this conservative default rather than being rejected
# outright — a real gateway usually wants to fail safe-but-usable, not
# hard-block traffic from a team that just wasn't provisioned yet.
DEFAULT_TEAM_CONFIG = TeamConfig(
    team_id="__default__",
    requests_per_minute=5,
    burst_capacity=5,
    daily_budget_usd=1.00,
)


def get_team_config(team_id: str) -> TeamConfig:
    return TEAM_CONFIGS.get(team_id, DEFAULT_TEAM_CONFIG)
