"""Normalize 24h volume to EUR (quote currency) for quality and liquidity checks."""

from decimal import Decimal

from app.models import MarketSnapshot


def volume_24h_eur(snapshot: MarketSnapshot) -> Decimal | None:
    """Return 24h volume in EUR using volumeQuote when available."""
    raw = snapshot.raw_json or {}
    volume_quote = raw.get("volumeQuote") or raw.get("volume_quote")
    if volume_quote not in (None, ""):
        try:
            return Decimal(str(volume_quote))
        except Exception:
            pass

    if raw.get("volume_stored_as_quote") in {"true", True, "1"}:
        if snapshot.volume_24h is not None:
            return snapshot.volume_24h

    if snapshot.volume_24h is None:
        return None

    if snapshot.last is None or snapshot.last <= 0:
        return snapshot.volume_24h

    # Harvest stores quote EUR in volume_24h when volumeQuote was used.
    # Heuristic: quote volume in EUR is typically >> last price (e.g. €6M vs €90k).
    if snapshot.volume_24h > snapshot.last * Decimal("100"):
        return snapshot.volume_24h

    # Legacy rows: Bitvavo base-currency volume — convert via last price.
    return snapshot.volume_24h * snapshot.last
