"""
Who is calling, and what may they see?

One switch controls everything. With ADMIN_API_KEY unset the gateway is OPEN:
no keys needed, callers name their own team. That suits a laptop demo and
nothing else. With it set, every /v1 endpoint needs `Authorization: Bearer <key>`:

  - the admin key can do everything, for any team
  - a team key can send requests and read data for its own team only. The team
    comes from the key, never from the request body, so nobody can spend
    another team's budget by typing its name
"""
from __future__ import annotations

import hmac
from dataclasses import dataclass

from fastapi import HTTPException

from app.core.store import Store

MIN_ADMIN_KEY_LENGTH = 16


@dataclass(frozen=True)
class Principal:
    role: str             # "admin" | "team"
    team_id: str | None   # None for admin: not tied to any one team

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    def scope(self, requested_team_id: str | None) -> str | None:
        """The team this caller's query applies to. None means all teams,
        which only an admin can get."""
        if self.is_admin:
            return requested_team_id
        if requested_team_id not in (None, self.team_id):
            raise HTTPException(status_code=403, detail=f"this API key belongs to team '{self.team_id}'")
        return self.team_id


def validate_admin_key(key: str | None) -> str | None:
    if key and len(key) < MIN_ADMIN_KEY_LENGTH:
        raise RuntimeError(f"ADMIN_API_KEY must be at least {MIN_ADMIN_KEY_LENGTH} characters")
    return key or None


async def authenticate(authorization: str | None, admin_key: str | None, store: Store) -> Principal:
    if admin_key is None:
        return Principal(role="admin", team_id=None)

    scheme, _, token = (authorization or "").partition(" ")
    token = token.strip()
    if scheme.lower() == "bearer" and token:
        # compare_digest takes the same time wherever the first difference is,
        # so response times don't help anyone guess the key.
        if hmac.compare_digest(token.encode(), admin_key.encode()):
            return Principal(role="admin", team_id=None)
        team_id = await store.team_for_key(token)
        if team_id is not None:
            return Principal(role="team", team_id=team_id)

    raise HTTPException(
        status_code=401, detail="missing or invalid API key", headers={"WWW-Authenticate": "Bearer"}
    )
