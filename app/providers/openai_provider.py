"""
OpenAI adapter. Optional — only wire this in if you want one real paid
provider in your demo for authenticity. Everything else in the gateway
works identically whether this is enabled or not, which is the whole point
of the abstraction.
"""
from __future__ import annotations

import httpx

from app.core.schemas import ChatRequest, ProviderError
from app.providers.base import LLMProvider

# Prices as of gateway build time — hardcode a source-of-truth constant like
# this rather than scattering magic numbers; when prices change you edit
# one place. (In a real system you'd pull this from a config file.)
PRICING = {
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
}


class OpenAIProvider(LLMProvider):
    name = "openai"

    def __init__(self, api_key: str, base_url: str = "https://api.openai.com/v1", timeout: float = 30.0):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    async def _call(self, request: ChatRequest, model_id: str) -> tuple[str, int, int, str]:
        self.input_price_per_1m, self.output_price_per_1m = PRICING.get(model_id, (0.0, 0.0))

        payload = {
            "model": model_id,
            "messages": [{"role": m.role.value, "content": m.content} for m in request.messages],
            "temperature": request.temperature,
        }
        if request.max_tokens:
            payload["max_tokens"] = request.max_tokens

        headers = {"Authorization": f"Bearer {self.api_key}"}

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(f"{self.base_url}/chat/completions", json=payload, headers=headers)
        except httpx.ConnectError as e:
            raise ProviderError(self.name, f"connection failed: {e}", retryable=True)
        except httpx.TimeoutException as e:
            raise ProviderError(self.name, f"timeout: {e}", retryable=True)

        if resp.status_code != 200:
            retryable = resp.status_code >= 500 or resp.status_code == 429
            raise ProviderError(self.name, f"HTTP {resp.status_code}: {resp.text[:200]}",
                                 retryable=retryable, status_code=resp.status_code)

        data = resp.json()
        choice = data["choices"][0]
        content = choice["message"]["content"]
        finish_reason = choice["finish_reason"]
        usage = data.get("usage", {})
        return content, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0), finish_reason

    async def health_check(self) -> bool:
        try:
            headers = {"Authorization": f"Bearer {self.api_key}"}
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(f"{self.base_url}/models", headers=headers)
            return resp.status_code == 200
        except Exception:
            return False
