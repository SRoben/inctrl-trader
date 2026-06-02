"""AI provider abstraction — intelligence only, no execution."""

from dataclasses import dataclass
from typing import Any, Protocol

from app.ai.models import AIClassificationInput, AIClassificationOutput


class AIProviderError(Exception):
    """Raised when provider call fails or returns unusable output."""

    def __init__(self, message: str, *, provider: str | None = None) -> None:
        self.provider = provider
        super().__init__(message)


@dataclass(frozen=True)
class ProviderClassificationResult:
    raw_json: dict[str, Any]
    classification: AIClassificationOutput


class AIProvider(Protocol):
    provider_name: str

    async def classify(self, item: AIClassificationInput) -> ProviderClassificationResult:
        """Classify a news/macro item into structured JSON."""
