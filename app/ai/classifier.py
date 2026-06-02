"""Build prompts and validate provider output."""

from app.ai.base import AIProvider, AIProviderError, ProviderClassificationResult
from app.ai.models import AIClassificationInput, AIClassificationOutput


class AIContextClassifier:
    """Classify macro/news context via an abstract AI provider."""

    def __init__(self, provider: AIProvider) -> None:
        self._provider = provider

    @property
    def provider_name(self) -> str:
        return self._provider.provider_name

    async def classify(self, item: AIClassificationInput) -> ProviderClassificationResult:
        try:
            return await self._provider.classify(item)
        except AIProviderError:
            raise
        except Exception as exc:
            raise AIProviderError(
                f"Unexpected provider failure: {exc}",
                provider=self._provider.provider_name,
            ) from exc

    @staticmethod
    def deterministic_fallback() -> AIClassificationOutput:
        return AIClassificationOutput(
            macro_view="neutral",
            crypto_impact="neutral",
            affected_assets=[],
            affected_markets=["crypto"],
            narrative_type="unknown",
            urgency="low",
            confidence=0.0,
            expiry_minutes=0,
            reason="AI disabled; neutral deterministic fallback.",
        )
