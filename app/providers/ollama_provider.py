"""
Ollama adapter. This is what lets you run and demo the whole gateway for
$0 — Ollama serves local models over a simple HTTP API on localhost:11434.

To use for real: `ollama pull llama3.1:8b` and `ollama pull mistral:7b`,
then `ollama serve` (or just run the app — recent Ollama versions auto-start).
"""
from __future__ import annotations

import json
from collections.abc import AsyncGenerator

import httpx

from app.core.schemas import ChatRequest, ProviderError
from app.providers.base import CONNECT_TIMEOUT_SECONDS, LLMProvider, StreamChunk


def _finish_reason(data: dict) -> str:
    # `done` is true for ANY finished response, including one cut off by the
    # token limit. `done_reason` is the field that says which it was.
    return data.get("done_reason") or ("stop" if data.get("done") else "length")


class OllamaProvider(LLMProvider):
    name = "ollama"
    # Local inference is free — cost is compute you already own, not a
    # per-token bill. We keep this explicit ($0.0) rather than omitting it,
    # so cost calculations and dashboards are consistent across providers.
    input_price_per_1m = 0.0
    output_price_per_1m = 0.0

    def __init__(self, base_url: str = "http://localhost:11434", timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = httpx.Timeout(timeout, connect=CONNECT_TIMEOUT_SECONDS)

    def _payload(self, request: ChatRequest, model_id: str, stream: bool) -> dict:
        payload = {
            "model": model_id,
            "messages": [{"role": m.role.value, "content": m.content} for m in request.messages],
            "stream": stream,
            "options": {"temperature": request.temperature},
        }
        if request.max_tokens:
            payload["options"]["num_predict"] = request.max_tokens
        return payload

    async def _call(self, request: ChatRequest, model_id: str) -> tuple[str, int, int, str]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(f"{self.base_url}/api/chat", json=self._payload(request, model_id, False))
        if resp.status_code != 200:
            raise self._http_error(resp.status_code, resp.text)

        data = resp.json()
        # Ollama reports token counts as prompt_eval_count / eval_count
        return (
            data["message"]["content"],
            data.get("prompt_eval_count", 0),
            data.get("eval_count", 0),
            _finish_reason(data),
        )

    async def _stream(self, request: ChatRequest, model_id: str) -> AsyncGenerator[StreamChunk, None]:
        # Ollama streams newline-delimited JSON objects, the last with done=true.
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            async with client.stream(
                "POST", f"{self.base_url}/api/chat", json=self._payload(request, model_id, True)
            ) as resp:
                if resp.status_code != 200:
                    raise self._http_error(resp.status_code, (await resp.aread()).decode(errors="replace"))
                async for line in resp.aiter_lines():
                    if not line.strip():
                        continue
                    data = json.loads(line)
                    if "error" in data:  # Ollama reports mid-stream failures in-band
                        raise ProviderError(self.name, str(data["error"])[:200], retryable=True)
                    done = bool(data.get("done"))
                    yield StreamChunk(
                        content=data.get("message", {}).get("content", ""),
                        finish_reason=_finish_reason(data) if done else None,
                        input_tokens=data.get("prompt_eval_count", 0),
                        output_tokens=data.get("eval_count", 0),
                    )
                    if done:
                        return

    async def health_check(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
            return resp.status_code == 200
        except Exception:
            return False
