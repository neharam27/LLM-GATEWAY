"""
OpenAI adapter. Optional: it is wired in only when OPENAI_API_KEY is set, and
everything else in the gateway works the same without it, which is the whole
point of the abstraction. Gemini speaks the same protocol, so its adapter
(gemini_provider.py) builds on this one.
"""
from __future__ import annotations

import json
from collections.abc import AsyncGenerator

import httpx

from app.core.schemas import ChatRequest, ProviderError
from app.providers.base import CONNECT_TIMEOUT_SECONDS, LLMProvider, StreamChunk

# USD per million (input, output) tokens, checked against OpenAI's pricing page in
# December 2026. When prices change, edit this one place. A model that isn't
# listed is refused at start-up, so that it can't be billed as free.
DEFAULT_MODEL = "gpt-6-luna"
PRICING = {
    "gpt-6-luna": (0.10, 0.50),
    "gpt-4o": (2.50, 10.00),  # OpenAI shuts gpt-4o and gpt-4o-mini down on 2027-01-14
    "gpt-4o-mini": (0.15, 0.60),
}


class OpenAIProvider(LLMProvider):
    name = "openai"
    pricing = PRICING
    # OpenAI deprecated "max_tokens" in favour of this name.
    max_tokens_field = "max_completion_tokens"

    def __init__(self, api_key: str, base_url: str = "https://api.openai.com/v1", timeout: float = 30.0):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = httpx.Timeout(timeout, connect=CONNECT_TIMEOUT_SECONDS)

    def prices_for(self, model_id: str) -> tuple[float, float]:
        return self.pricing.get(model_id, (0.0, 0.0))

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
            payload[self.max_tokens_field] = request.max_tokens
        return payload

    @staticmethod
    def _output_tokens(usage: dict) -> int:
        """Reasoning ("thinking") tokens are billed as output, and not every
        API counts them in completion_tokens. The total includes them."""
        completion = usage.get("completion_tokens") or 0
        total = usage.get("total_tokens") or 0
        return max(completion, total - (usage.get("prompt_tokens") or 0))

    @staticmethod
    def _rejected_temperature(status_code: int, body: str, payload: dict) -> bool:
        """Some reasoning models accept only the default temperature."""
        return status_code == 400 and "temperature" in payload and "temperature" in body.lower()

    async def _call(self, request: ChatRequest, model_id: str) -> tuple[str, int, int, str]:
        payload = self._payload(request, model_id)
        url = f"{self.base_url}/chat/completions"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, json=payload, headers=self._headers)
            if self._rejected_temperature(resp.status_code, resp.text, payload):
                del payload["temperature"]
                resp = await client.post(url, json=payload, headers=self._headers)
        if resp.status_code != 200:
            raise self._http_error(resp.status_code, resp.text)

        data = resp.json()
        choice = data["choices"][0]
        usage = data.get("usage") or {}
        return (
            choice["message"].get("content") or "",
            usage.get("prompt_tokens", 0),
            self._output_tokens(usage),
            choice["finish_reason"],
        )

    async def _stream(self, request: ChatRequest, model_id: str) -> AsyncGenerator[StreamChunk, None]:
        # include_usage makes OpenAI send token counts in one extra event
        # after the text. Without it a streamed call would look free.
        payload = {**self._payload(request, model_id), "stream": True, "stream_options": {"include_usage": True}}
        finish_reason: str | None = None
        usage: dict = {}

        url = f"{self.base_url}/chat/completions"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.send(client.build_request("POST", url, json=payload, headers=self._headers), stream=True)
            try:
                if resp.status_code != 200:
                    body = (await resp.aread()).decode(errors="replace")
                    if not self._rejected_temperature(resp.status_code, body, payload):
                        raise self._http_error(resp.status_code, body)
                    del payload["temperature"]
                    await resp.aclose()
                    resp = await client.send(
                        client.build_request("POST", url, json=payload, headers=self._headers), stream=True)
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
                    for choice in data.get("choices") or []:
                        finish_reason = choice.get("finish_reason") or finish_reason
                        text = (choice.get("delta") or {}).get("content")
                        if text:
                            yield StreamChunk(content=text)
            finally:
                await resp.aclose()

        yield StreamChunk(
            finish_reason=finish_reason,  # stays None if the stream was cut off
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=self._output_tokens(usage),
        )

    async def health_check(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(f"{self.base_url}/models", headers=self._headers)
            return resp.status_code == 200
        except Exception:
            return False
