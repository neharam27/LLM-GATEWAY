"""
Google Gemini adapter, used as the backup for OpenAI. Gemini offers an
OpenAI-compatible endpoint, so only the address, the prices and one parameter
name differ.
"""
from __future__ import annotations

from app.core.schemas import ProviderError
from app.providers.openai_provider import OpenAIProvider

# USD per million (input, output) tokens, checked against Google's pricing page
# in December 2026. These are the prices from 2027-01-01; gemini-3.8-flash costs
# half as much until then, so until then budgets overcount slightly.
DEFAULT_MODEL = "gemini-3.8-flash"
PRICING = {
    "gemini-3.8-flash": (1.50, 7.50),
    "gemini-3.6-flash": (1.50, 7.50),
    "gemini-4-hydrogen": (1.50, 7.50),
    "gemini-4-neon": (3.00, 15.00),
    "gemini-4-carbon": (4.00, 20.00),
}


class GeminiProvider(OpenAIProvider):
    name = "gemini"
    pricing = PRICING
    max_tokens_field = "max_tokens"

    def __init__(self, api_key: str, base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai",
                 timeout: float = 30.0):
        super().__init__(api_key, base_url, timeout)

    def _http_error(self, status_code: int, body: str) -> ProviderError:
        # Gemini answers a bad or expired key with 400, not 401. Left as 400 it
        # would be blamed on the caller and the circuit would never open.
        if status_code == 400 and "api key" in body.lower():
            status_code = 401
        return super()._http_error(status_code, body)
