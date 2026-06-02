"""Deterministic headline → event type classification."""

from dataclasses import dataclass

from app.events.taxonomy import normalize_event_type

_KEYWORD_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("fed_rate_hike", ("rate hike", "fed hike", "hawkish fed", "tightening cycle")),
    ("fed_rate_cut", ("rate cut", "fed cut", "dovish fed", "easing cycle")),
    ("cpi_hot", ("cpi hot", "inflation surprise", "hot cpi", "inflation above")),
    ("cpi_cool", ("cpi cool", "disinflation", "cool cpi", "inflation below")),
    ("etf_approval", ("etf approved", "etf approval", "spot etf launch")),
    ("etf_rejection", ("etf rejected", "etf denial", "etf delay denied")),
    ("institutional_buy", ("institutional buy", "treasury buy", "corporate buy")),
    ("institutional_sell", ("institutional sell", "treasury sell", "corporate sell")),
    ("exchange_hack", ("exchange hack", "exchange exploit", "hot wallet breach")),
    ("exchange_listing", ("exchange listing", "listed on", "new listing")),
    ("exchange_delisting", ("delisting", "exchange delist")),
    ("sec_action", ("sec charges", "sec lawsuit", "sec enforcement")),
    ("regulation_positive", ("regulatory clarity", "friendly regulation", "license granted")),
    ("regulation_negative", ("regulatory crackdown", "ban crypto", "restrict crypto")),
    ("tariff_escalation", ("tariff hike", "trade war", "tariff escalation")),
    ("tariff_relief", ("tariff relief", "tariff pause", "trade deal")),
    ("macro_liquidity_positive", ("liquidity injection", "qe ", "balance sheet expansion")),
    ("macro_liquidity_negative", ("liquidity drain", "qt ", "tight liquidity")),
    ("stablecoin_event", ("stablecoin depeg", "usdc depeg", "usdt depeg")),
    ("protocol_upgrade", ("protocol upgrade", "hard fork", "network upgrade")),
    ("chain_outage", ("chain outage", "network halt", "validator outage")),
    ("ecosystem_launch", ("mainnet launch", "ecosystem launch", "token launch")),
    ("ai_narrative", (" ai ", "artificial intelligence", "ai token", "ai narrative")),
    ("gaming_narrative", ("gaming token", "gamefi", "gaming narrative")),
    ("meme_narrative", ("meme coin", "meme rally", "meme season")),
)


@dataclass(frozen=True)
class ClassifiedEvent:
    event_type: str
    headline: str
    region: str
    narrative_tags: tuple[str, ...]
    explanation: str

    def to_dict(self) -> dict:
        return {
            "event_type": self.event_type,
            "headline": self.headline,
            "region": self.region,
            "narrative_tags": list(self.narrative_tags),
            "explanation": self.explanation,
        }


def classify_headline(
    headline: str,
    *,
    region: str = "global",
    narrative_type: str | None = None,
) -> ClassifiedEvent:
    text = headline.lower()
    matched: str | None = None
    for event_type, keywords in _KEYWORD_RULES:
        if any(keyword in text for keyword in keywords):
            matched = event_type
            break

    if matched is None and narrative_type:
        matched = normalize_event_type(narrative_type)

    event_type = normalize_event_type(matched)
    tags: list[str] = []
    if narrative_type:
        tags.append(narrative_type.strip().lower())
    if event_type.endswith("_narrative"):
        tags.append(event_type.replace("_narrative", ""))

    explanation = (
        f"Classified as {event_type} from headline keywords."
        if matched
        else f"No strong keyword match; classified as {event_type}."
    )
    return ClassifiedEvent(
        event_type=event_type,
        headline=headline,
        region=region.strip().lower() or "global",
        narrative_tags=tuple(tags),
        explanation=explanation,
    )
