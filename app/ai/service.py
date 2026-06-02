"""Persist, validate, and audit AI classifications."""

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.base import AIProviderError
from app.ai.classifier import AIContextClassifier
from app.ai.intelligence import AIIntelligenceAggregator, AIIntelligenceContext
from app.ai.models import (
    AIClassificationInput,
    AIClassificationOutput,
    AIClassificationResult,
)
from app.ai.openai_provider import OpenAIProvider
from app.audit_service import AuditLogService
from app.config import Settings
from app.models import AIClassification
from app.secrets_safety import sanitize_mapping


class AIClassificationService:
    """Orchestrate AI classification with validation, storage, and audit."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._aggregator = AIIntelligenceAggregator(settings)

    def _build_classifier(self) -> AIContextClassifier | None:
        if not self._settings.ai_enabled:
            return None
        provider = self._settings.ai_provider.lower().strip()
        if provider == "openai":
            return AIContextClassifier(OpenAIProvider(self._settings))
        return None

    async def classify(
        self,
        item: AIClassificationInput,
        *,
        correlation_id: str,
    ) -> AIClassificationResult:
        audit = AuditLogService(self._session)

        if not self._settings.ai_enabled:
            fallback = AIContextClassifier.deterministic_fallback()
            await audit.record_event(
                correlation_id=correlation_id,
                event_type="ai.classify.disabled",
                event_source="ai_classification_service",
                payload_json={
                    "headline": item.headline,
                    "source": item.source,
                    "fallback": fallback.model_dump(),
                },
            )
            return AIClassificationResult(
                accepted=False,
                classification=fallback,
                rejection_reason="ai_disabled",
                provider="deterministic_fallback",
                correlation_id=correlation_id,
                fallback=True,
            )

        classifier = self._build_classifier()
        if classifier is None:
            fallback = AIContextClassifier.deterministic_fallback()
            await audit.record_event(
                correlation_id=correlation_id,
                event_type="ai.classify.unsupported_provider",
                event_source="ai_classification_service",
                payload_json={"provider": self._settings.ai_provider},
            )
            return AIClassificationResult(
                accepted=False,
                classification=fallback,
                rejection_reason="unsupported_provider",
                provider="deterministic_fallback",
                correlation_id=correlation_id,
                fallback=True,
            )

        raw_input = sanitize_mapping(item.model_dump(mode="json"))
        try:
            provider_result = await classifier.classify(item)
        except AIProviderError as exc:
            await audit.record_event(
                correlation_id=correlation_id,
                event_type="ai.classify.provider_error",
                event_source="ai_classification_service",
                payload_json={
                    "headline": item.headline,
                    "provider": classifier.provider_name,
                    "error": str(exc),
                },
            )
            await self._store_rejected(
                correlation_id=correlation_id,
                item=item,
                raw_input=raw_input,
                classification_json={},
                confidence=Decimal("0"),
                reason=str(exc),
            )
            return AIClassificationResult(
                accepted=False,
                classification=None,
                rejection_reason=str(exc),
                provider=classifier.provider_name,
                correlation_id=correlation_id,
            )

        classification = provider_result.classification
        rejection = self._validate_classification(classification)
        accepted = rejection is None
        expires = classification.expires_at()

        row = AIClassification(
            correlation_id=correlation_id,
            source=item.source,
            headline=item.headline,
            raw_input_json=raw_input,
            classification_json=provider_result.raw_json,
            confidence=Decimal(str(classification.confidence)),
            accepted=accepted,
            rejection_reason=rejection,
            expires_utc=expires,
        )
        self._session.add(row)
        await self._session.flush()

        await audit.record_event(
            correlation_id=correlation_id,
            event_type="ai.classify.accepted" if accepted else "ai.classify.rejected",
            event_source="ai_classification_service",
            payload_json={
                "id": str(row.id),
                "provider": classifier.provider_name,
                "accepted": accepted,
                "rejection_reason": rejection,
                "classification": provider_result.raw_json,
            },
        )

        return AIClassificationResult(
            accepted=accepted,
            classification=classification if accepted else classification,
            rejection_reason=rejection,
            provider=classifier.provider_name,
            correlation_id=correlation_id,
            stored_id=str(row.id),
        )

    def _validate_classification(self, classification: AIClassificationOutput) -> str | None:
        min_conf = self._settings.ai_min_confidence
        if classification.confidence < min_conf and not self._settings.ai_allow_low_confidence:
            return f"confidence_below_minimum:{classification.confidence:.3f}<{min_conf:.3f}"
        if classification.is_contradictory():
            return "contradictory_macro_and_crypto_signals"
        if not classification.reason.strip():
            return "missing_reason"
        return None

    async def _store_rejected(
        self,
        *,
        correlation_id: str,
        item: AIClassificationInput,
        raw_input: dict,
        classification_json: dict,
        confidence: Decimal,
        reason: str,
    ) -> None:
        row = AIClassification(
            correlation_id=correlation_id,
            source=item.source,
            headline=item.headline,
            raw_input_json=raw_input,
            classification_json=classification_json,
            confidence=confidence,
            accepted=False,
            rejection_reason=reason,
            expires_utc=None,
        )
        self._session.add(row)
        await self._session.flush()

    async def build_intelligence_context(self) -> AIIntelligenceContext:
        rows = await self._aggregator.load_active(self._session)
        return self._aggregator.build_context(rows)

    async def latest_classifications(self, *, limit: int = 20) -> list[dict]:
        rows = await self._session.execute(
            select(AIClassification)
            .order_by(AIClassification.created_utc.desc())
            .limit(limit)
        )
        return [self._row_to_dict(row) for row in rows.scalars()]

    async def build_status(self) -> dict:
        ctx = await self.build_intelligence_context()
        return {
            "enabled": self._settings.ai_enabled,
            "provider": self._settings.ai_provider,
            "model": self._settings.ai_model if self._settings.ai_enabled else None,
            "min_confidence": self._settings.ai_min_confidence,
            "allow_low_confidence": self._settings.ai_allow_low_confidence,
            "max_context_age_minutes": self._settings.ai_max_context_age_minutes,
            "active_classifications": ctx.active_count,
            "opportunity_multiplier": str(ctx.opportunity_multiplier),
            "reinforce_risk_off": ctx.reinforce_risk_off,
            "explanation": ctx.explanation,
            "api_key_configured": bool(self._settings.ai_api_key.strip()),
        }

    @staticmethod
    def _row_to_dict(row: AIClassification) -> dict:
        return {
            "id": str(row.id),
            "correlation_id": row.correlation_id,
            "source": row.source,
            "headline": row.headline,
            "confidence": str(row.confidence),
            "accepted": row.accepted,
            "rejection_reason": row.rejection_reason,
            "classification": row.classification_json,
            "created_utc": row.created_utc.isoformat(),
            "expires_utc": row.expires_utc.isoformat() if row.expires_utc else None,
        }
