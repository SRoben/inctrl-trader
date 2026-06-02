"""Canonical historical event types."""

from typing import Final

EVENT_TYPES: Final[frozenset[str]] = frozenset({
    "fed_rate_hike",
    "fed_rate_cut",
    "cpi_hot",
    "cpi_cool",
    "etf_approval",
    "etf_rejection",
    "institutional_buy",
    "institutional_sell",
    "exchange_hack",
    "exchange_listing",
    "exchange_delisting",
    "sec_action",
    "regulation_positive",
    "regulation_negative",
    "tariff_escalation",
    "tariff_relief",
    "macro_liquidity_positive",
    "macro_liquidity_negative",
    "stablecoin_event",
    "protocol_upgrade",
    "chain_outage",
    "ecosystem_launch",
    "ai_narrative",
    "gaming_narrative",
    "meme_narrative",
    "unknown",
})

NARRATIVE_EVENT_ALIASES: Final[dict[str, str]] = {
    "etf": "etf_approval",
    "risk_off": "macro_liquidity_negative",
    "risk_on": "macro_liquidity_positive",
    "regulatory": "regulation_negative",
    "geopolitical": "tariff_escalation",
    "liquidity_crisis": "macro_liquidity_negative",
    "ai": "ai_narrative",
    "gaming": "gaming_narrative",
    "meme": "meme_narrative",
}


def is_valid_event_type(event_type: str) -> bool:
    return event_type in EVENT_TYPES


def normalize_event_type(event_type: str | None) -> str:
    if not event_type:
        return "unknown"
    normalized = event_type.strip().lower().replace("-", "_").replace(" ", "_")
    if normalized in EVENT_TYPES:
        return normalized
    if normalized in NARRATIVE_EVENT_ALIASES:
        return NARRATIVE_EVENT_ALIASES[normalized]
    return "unknown"
