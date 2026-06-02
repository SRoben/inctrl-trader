"""Structured AI classification models and validation."""

from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field, field_validator

MacroView = Literal["risk_on", "risk_off", "neutral", "mixed"]
CryptoImpact = Literal["bullish", "bearish", "neutral", "mixed"]
NarrativeType = Literal[
    "ETF",
    "institutional_adoption",
    "regulation",
    "exchange_listing",
    "ecosystem_launch",
    "AI",
    "gaming",
    "meme",
    "macro_liquidity",
    "unknown",
]
Urgency = Literal["low", "medium", "high"]
AffectedMarket = Literal["crypto", "stocks", "etfs", "macro"]

MACRO_VIEWS = frozenset({"risk_on", "risk_off", "neutral", "mixed"})
CRYPTO_IMPACTS = frozenset({"bullish", "bearish", "neutral", "mixed"})
NARRATIVE_TYPES = frozenset({
    "ETF",
    "institutional_adoption",
    "regulation",
    "exchange_listing",
    "ecosystem_launch",
    "AI",
    "gaming",
    "meme",
    "macro_liquidity",
    "unknown",
})
URGENCY_LEVELS = frozenset({"low", "medium", "high"})
AFFECTED_MARKETS = frozenset({"crypto", "stocks", "etfs", "macro"})


class AIClassificationInput(BaseModel):
    headline: str = Field(min_length=1, max_length=512)
    body: str | None = Field(default=None, max_length=8000)
    source: str = Field(min_length=1, max_length=128)
    region: str = Field(min_length=1, max_length=32)
    asset: str | None = Field(default=None, max_length=32)
    timestamp: datetime | None = None

    @field_validator("headline", "source", "region")
    @classmethod
    def strip_required(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be empty")
        return stripped


class AIClassificationOutput(BaseModel):
    macro_view: MacroView
    crypto_impact: CryptoImpact
    affected_assets: list[str] = Field(default_factory=list)
    affected_markets: list[str] = Field(default_factory=list)
    narrative_type: NarrativeType
    urgency: Urgency
    confidence: float = Field(ge=0.0, le=1.0)
    expiry_minutes: int = Field(ge=0, le=10080)
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("affected_assets")
    @classmethod
    def normalize_assets(cls, assets: list[str]) -> list[str]:
        return [item.strip().upper() for item in assets if item.strip()]

    @field_validator("affected_markets")
    @classmethod
    def validate_markets(cls, markets: list[str]) -> list[str]:
        normalized: list[str] = []
        for market in markets:
            key = market.strip().lower()
            if key in AFFECTED_MARKETS:
                normalized.append(key)
        return normalized

    def is_contradictory(self) -> bool:
        if self.confidence < 0.70:
            return False
        if self.macro_view == "risk_off" and self.crypto_impact == "bullish":
            return True
        if self.macro_view == "risk_on" and self.crypto_impact == "bearish":
            return True
        return False

    def expires_at(self, *, base: datetime | None = None) -> datetime | None:
        if self.expiry_minutes <= 0:
            return None
        base = base or datetime.now(UTC)
        return base.replace(microsecond=0) + timedelta(minutes=self.expiry_minutes)


class AIClassificationResult(BaseModel):
    accepted: bool
    classification: AIClassificationOutput | None = None
    rejection_reason: str | None = None
    provider: str
    correlation_id: str
    stored_id: str | None = None
    fallback: bool = False

    def to_public_dict(self) -> dict:
        payload = {
            "accepted": self.accepted,
            "provider": self.provider,
            "correlation_id": self.correlation_id,
            "fallback": self.fallback,
            "rejection_reason": self.rejection_reason,
            "stored_id": self.stored_id,
        }
        if self.classification is not None:
            payload["classification"] = self.classification.model_dump()
        return payload
