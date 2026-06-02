"""OpenAI-backed AI context classifier."""

import json
from typing import Any

import httpx

from app.ai.base import AIProviderError, ProviderClassificationResult
from app.ai.models import AIClassificationInput, AIClassificationOutput
from app.config import Settings
from app.secrets_safety import sanitize_mapping

SYSTEM_PROMPT = """You classify crypto/macro news for a deterministic trading intelligence system.
Return ONLY valid JSON matching this schema:
{
  "macro_view": "risk_on|risk_off|neutral|mixed",
  "crypto_impact": "bullish|bearish|neutral|mixed",
  "affected_assets": ["BTC", "ETH"],
  "affected_markets": ["crypto", "stocks", "etfs", "macro"],
  "narrative_type": (
    "ETF|institutional_adoption|regulation|exchange_listing|"
    "ecosystem_launch|AI|gaming|meme|macro_liquidity|unknown"
  ),
  "urgency": "low|medium|high",
  "confidence": 0.0,
  "expiry_minutes": 0,
  "reason": "short explanation"
}
Do not invent prices, volumes, or market data. Classify context only."""


class OpenAIProvider:
    provider_name = "openai"

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def classify(self, item: AIClassificationInput) -> ProviderClassificationResult:
        api_key = self._settings.ai_api_key.strip()
        if not api_key:
            raise AIProviderError("AI_API_KEY not configured", provider=self.provider_name)

        model = self._settings.ai_model.strip()
        if not model:
            raise AIProviderError("AI_MODEL not configured", provider=self.provider_name)

        user_prompt = self._build_prompt(item)
        timeout = self._settings.ai_request_timeout_seconds

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": model,
                        "messages": [
                            {"role": "system", "content": SYSTEM_PROMPT},
                            {"role": "user", "content": user_prompt},
                        ],
                        "response_format": {"type": "json_object"},
                        "temperature": 0.1,
                    },
                )
        except httpx.TimeoutException as exc:
            raise AIProviderError("OpenAI request timed out", provider=self.provider_name) from exc
        except httpx.HTTPError as exc:
            raise AIProviderError(
                f"OpenAI HTTP error: {exc}",
                provider=self.provider_name,
            ) from exc

        if response.status_code >= 400:
            detail = self._safe_error_body(response)
            raise AIProviderError(
                f"OpenAI API error {response.status_code}: {detail}",
                provider=self.provider_name,
            )

        payload = response.json()
        content = self._extract_content(payload)
        raw_json = self._parse_json(content)
        sanitized = sanitize_mapping(raw_json)
        try:
            classification = AIClassificationOutput.model_validate(sanitized)
        except Exception as exc:
            raise AIProviderError(
                f"OpenAI output failed schema validation: {exc}",
                provider=self.provider_name,
            ) from exc

        return ProviderClassificationResult(raw_json=sanitized, classification=classification)

    @staticmethod
    def _build_prompt(item: AIClassificationInput) -> str:
        parts = [
            f"Headline: {item.headline}",
            f"Source: {item.source}",
            f"Region: {item.region}",
        ]
        if item.body:
            parts.append(f"Body: {item.body}")
        if item.asset:
            parts.append(f"Asset focus: {item.asset}")
        if item.timestamp:
            parts.append(f"Timestamp: {item.timestamp.isoformat()}")
        return "\n".join(parts)

    @staticmethod
    def _extract_content(payload: dict[str, Any]) -> str:
        try:
            return payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise AIProviderError("OpenAI response missing message content") from exc

    @staticmethod
    def _parse_json(content: str) -> dict[str, Any]:
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as exc:
            raise AIProviderError(f"OpenAI returned invalid JSON: {exc}") from exc
        if not isinstance(parsed, dict):
            raise AIProviderError("OpenAI JSON root must be an object")
        return parsed

    @staticmethod
    def _safe_error_body(response: httpx.Response) -> str:
        try:
            body = response.json()
            if isinstance(body, dict):
                return str(sanitize_mapping(body))
        except Exception:
            pass
        text = response.text[:200]
        return text if text else "unknown error"
