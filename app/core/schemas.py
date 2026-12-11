"""
Core data contracts for the LLM Gateway.

Everything in the gateway — rate limiting, fallback routing, observability —
operates on these shapes. Every provider adapter (OpenAI, Anthropic, Ollama)
must translate its native request/response format into these before anything
else in the system touches it.
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


TEAM_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"


class Role(str, Enum):
    system = "system"
    user = "user"
    assistant = "assistant"


class ChatMessage(BaseModel):
    role: Role
    content: str


class ChatRequest(BaseModel):
    """
    The ONE request shape every caller sends to the gateway, regardless of
    which provider ultimately serves it. This mirrors the OpenAI chat
    completions shape closely on purpose — it's the de facto standard, so
    mirroring it means callers can point their existing OpenAI client at us
    by just changing the base_url.
    """
    model: str = Field(..., description="Logical model tier, e.g. 'fast', 'balanced', 'best' — NOT a raw provider model id")
    messages: list[ChatMessage] = Field(..., min_length=1)
    temperature: float = Field(0.7, ge=0, le=2)
    max_tokens: Optional[int] = Field(None, ge=1)
    stream: bool = Field(False, description="Return the answer as server-sent events while it is generated")
    team_id: Optional[str] = Field(
        None, pattern=TEAM_ID_PATTERN,
        description="Team to rate-limit and bill. Optional with a team API key, which already identifies the team",
    )
    metadata: dict[str, Any] = Field(default_factory=dict)


class Usage(BaseModel):
    input_tokens: int
    output_tokens: int

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


class ChatResponse(BaseModel):
    """
    The ONE response shape returned to every caller, regardless of which
    provider actually served the request. This is what makes provider
    swaps and fallback invisible to the client.
    """
    id: str
    provider: str          # e.g. "ollama", "openai", "anthropic"
    model: str              # the ACTUAL model id that served this, e.g. "llama3.1:8b"
    requested_tier: str     # the logical tier the caller asked for, e.g. "fast"
    content: str
    usage: Usage
    latency_ms: float
    cost_usd: float
    finish_reason: str
    served_by_fallback: bool = False
    request_id: Optional[str] = None  # look up the full path at /v1/requests/{request_id}


class ProviderError(Exception):
    """Raised by provider adapters on any failure. Carries enough info for
    the resilience layer (Phase 3) to decide: retry, fallback, or give up."""

    def __init__(self, provider: str, message: str, retryable: bool,
                 status_code: Optional[int] = None, timed_out: bool = False):
        self.provider = provider
        self.message = message
        self.retryable = retryable
        self.status_code = status_code
        self.timed_out = timed_out
        super().__init__(f"[{provider}] {message}")

    @property
    def caused_by_caller(self) -> bool:
        """The provider is up and rejected THIS request. Not evidence of an
        outage. (401/403/404 are excluded: those mean our key or model
        config is wrong, which really does make the target unusable.)"""
        return self.status_code in (400, 413, 422)
