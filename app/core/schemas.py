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
    messages: list[ChatMessage]
    temperature: float = 0.7
    max_tokens: Optional[int] = None
    stream: bool = False
    team_id: str = Field(..., description="Identifies the calling team for rate limiting/budgets")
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


class ProviderError(Exception):
    """Raised by provider adapters on any failure. Carries enough info for
    the resilience layer (Phase 3) to decide: retry, fallback, or give up."""

    def __init__(self, provider: str, message: str, retryable: bool, status_code: Optional[int] = None):
        self.provider = provider
        self.message = message
        self.retryable = retryable
        self.status_code = status_code
        super().__init__(f"[{provider}] {message}")
