"""
Ollama adapter. This is what lets you run and demo the whole gateway for
$0 — Ollama serves local models over a simple HTTP API on localhost:11434.

To use for real: `ollama pull llama3.1:8b` and `ollama pull mistral:7b`,
then `ollama serve` (or just run the app — recent Ollama versions auto-start).
"""
from __future__ import annotations

import httpx

from app.core.schemas import ChatRequest, ProviderError
from app.providers.base import LLMProvider


class OllamaProvider(LLMProvider):
    name = "ollama"
    # Local inference is free — cost is compute you already own, not a
    # per-token bill. We keep this explicit ($0.0) rather than omitting it,
    # so cost calculations and dashboards are consistent across providers.
    input_price_per_1m = 0.0
    output_price_per_1m = 0.0

    def __init__(self, base_url: str = "http://localhost:11434", timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    async def _call(self, request: ChatRequest, model_id: str) -> tuple[str, int, int, str]:
        payload = {
            "model": model_id,
            "messages": [{"role": m.role.value, "content": m.content} for m in request.messages],
            "stream": False,
            "options": {"temperature": request.temperature},
        }
        if request.max_tokens:
            payload["options"]["num_predict"] = request.max_tokens

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(f"{self.base_url}/api/chat", json=payload)
        except httpx.ConnectError as e:
            raise ProviderError(self.name, f"connection failed: {e}", retryable=True)
        except httpx.TimeoutException as e:
            raise ProviderError(self.name, f"timeout: {e}", retryable=True)

        if resp.status_code != 200:
            # 5xx and 429 are worth retrying/falling back on; 4xx (bad request)
            # generally isn't — retrying the same malformed request just fails again.
            retryable = resp.status_code >= 500 or resp.status_code == 429
            raise ProviderError(self.name, f"HTTP {resp.status_code}: {resp.text[:200]}",
                                 retryable=retryable, status_code=resp.status_code)

        data = resp.json()
        content = data.get("message", {}).get("content", "")
        # Ollama reports token counts as prompt_eval_count / eval_count
        in_tok = data.get("prompt_eval_count", 0)
        out_tok = data.get("eval_count", 0)
        finish_reason = "stop" if data.get("done") else "length"
        return content, in_tok, out_tok, finish_reason

    async def health_check(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
            return resp.status_code == 200
        except Exception:
            return False
