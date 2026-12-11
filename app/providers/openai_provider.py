"""
OpenAI adapter. Optional — only wire this in if you want one real paid
provider in your demo for authenticity. Everything else in the gateway
works identically whether this is enabled or not, which is the whole point
of the abstraction.
"""
from __future__ import annotations

import json
from collections.abc import AsyncGenerator

import httpx

from app.core.schemas import ChatRequest, ProviderError
from app.providers.base import CONNECT_TIMEOUT_SECONDS, LLMProvider, StreamChunk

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
        self.timeout = httpx.Timeout(timeout, connect=CONNECT_TIMEOUT_SECONDS)

    def prices_for(self, model_id: str) -> tuple[float, float]:
        return PRICING.get(model_id, (0.0, 0.0))

    @property
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"}

    def _payload(self, request: ChatRequest, model_id: str) -> dict:
        payload = {
            "model": model_id,
            "messages": [{"role": m.role.value, "content": m.content} for m in request.messages],
            "temperature": request.temperature,
        }
        if request.max_tokens:
            payload["max_tokens"] = request.max_tokens
        return payload

    async def _call(self, request: ChatRequest, model_id: str) -> tuple[str, int, int, str]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                f"{self.base_url}/chat/completions", json=self._payload(request, model_id), headers=self._headers
            )
        if resp.status_code != 200:
            raise self._http_error(resp.status_code, resp.text)

        data = resp.json()
        choice = data["choices"][0]
        usage = data.get("usage") or {}
        return (
            choice["message"]["content"] or "",
            usage.get("prompt_tokens", 0),
            usage.get("completion_tokens", 0),
            choice["finish_reason"],
        )

    async def _stream(self, request: ChatRequest, model_id: str) -> AsyncGenerator[StreamChunk, None]:
        # include_usage makes OpenAI send token counts in one extra event
        # after the text. Without it a streamed call would look free.
        payload = {**self._payload(request, model_id), "stream": True, "stream_options": {"include_usage": True}}
        finish_reason: str | None = None
        usage: dict = {}

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            async with client.stream(
                "POST", f"{self.base_url}/chat/completions", json=payload, headers=self._headers
            ) as resp:
                if resp.status_code != 200:
                    raise self._http_error(resp.status_code, (await resp.aread()).decode(errors="replace"))
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    event = line[len("data:"):].strip()
                    if event == "[DONE]":
                        break
                    data = json.loads(event)
                    if "error" in data:
                        raise ProviderError(self.name, str(data["error"])[:200], retryable=True)
                    usage = data.get("usage") or usage
                    for choice in data.get("choices", []):
                        finish_reason = choice.get("finish_reason") or finish_reason
                        text = choice.get("delta", {}).get("content")
                        if text:
                            yield StreamChunk(content=text)

        yield StreamChunk(
            finish_reason=finish_reason,  # stays None if the stream was cut off
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
        )

    async def health_check(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(f"{self.base_url}/models", headers=self._headers)
            return resp.status_code == 200
        except Exception:
            return False
