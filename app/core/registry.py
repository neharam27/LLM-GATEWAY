"""
The model registry: maps logical tiers ("fast", "balanced", "best") to a
primary provider+model, and a fallback chain to try if the primary is
unhealthy. Callers never see provider or model IDs — they ask for a tier,
the registry + resilience layer (Phase 3) figure out who actually serves it.

This indirection is the core design decision of the whole gateway: it's
what makes provider outages invisible to callers.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.providers.base import LLMProvider


@dataclass
class ModelTarget:
    provider_name: str
    model_id: str


@dataclass
class TierConfig:
    tier: str
    primary: ModelTarget
    fallbacks: list[ModelTarget] = field(default_factory=list)


class ModelRegistry:
    def __init__(self, providers: dict[str, LLMProvider]):
        self.providers = providers
        self.tiers: dict[str, TierConfig] = {}

    def register_tier(self, tier: str, primary: ModelTarget, fallbacks: list[ModelTarget] | None = None):
        self.tiers[tier] = TierConfig(tier=tier, primary=primary, fallbacks=fallbacks or [])

    def get_tier(self, tier: str) -> TierConfig:
        if tier not in self.tiers:
            raise KeyError(f"Unknown model tier '{tier}'. Known tiers: {list(self.tiers)}")
        return self.tiers[tier]

    def get_provider(self, name: str) -> LLMProvider:
        return self.providers[name]


def build_default_registry(providers: dict[str, LLMProvider],
                           openai_model: str = "gpt-6-luna",
                           gemini_model: str = "gemini-3.8-flash") -> ModelRegistry:
    """
    Default tier config for the free/local setup:
      - fast     -> Ollama mistral:7b (cheap+quick), falls back to llama3.1:8b
      - balanced -> Ollama llama3.1:8b, falls back to mistral:7b
      - best     -> OpenAI, then Gemini as its backup, then local llama3.1:8b.
                    A cloud provider with no API key is left out of the chain.

    Edit this freely — the point is the SHAPE (primary + fallback chain per
    tier), not these specific model choices.
    """
    registry = ModelRegistry(providers)

    registry.register_tier(
        "fast",
        primary=ModelTarget("ollama", "mistral:7b"),
        fallbacks=[ModelTarget("ollama", "llama3.1:8b")],
    )
    registry.register_tier(
        "balanced",
        primary=ModelTarget("ollama", "llama3.1:8b"),
        fallbacks=[ModelTarget("ollama", "mistral:7b")],
    )

    cloud = [ModelTarget(name, model) for name, model in (("openai", openai_model), ("gemini", gemini_model))
             if name in providers]
    local = ModelTarget("ollama", "llama3.1:8b")
    if cloud:
        registry.register_tier("best", primary=cloud[0], fallbacks=[*cloud[1:], local])
    else:
        registry.register_tier("best", primary=local, fallbacks=[ModelTarget("ollama", "mistral:7b")])

    return registry
