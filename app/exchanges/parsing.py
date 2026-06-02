from decimal import Decimal, InvalidOperation
from typing import Any

from app.exchanges.base import TickerQuote
from app.exchanges.errors import BitvavoResponseError


def _parse_decimal(value: Any, field: str, market: str) -> Decimal:
    if value is None or value == "":
        raise BitvavoResponseError(f"missing ticker field: {field}", market=market)
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise BitvavoResponseError(
            f"invalid decimal for {field}: {value!r}",
            market=market,
        ) from exc


def _extract_ticker_item(payload: Any, market: str) -> dict[str, Any]:
    if isinstance(payload, list):
        if not payload:
            raise BitvavoResponseError("empty ticker response", market=market)
        item = payload[0]
    elif isinstance(payload, dict):
        item = payload
    else:
        raise BitvavoResponseError(
            f"unexpected ticker payload type: {type(payload).__name__}",
            market=market,
        )

    if not isinstance(item, dict):
        raise BitvavoResponseError("ticker payload item is not an object", market=market)

    response_market = item.get("market")
    if response_market is not None and str(response_market) != market:
        raise BitvavoResponseError(
            f"ticker market mismatch: expected {market}, got {response_market}",
            market=market,
        )

    return item


def parse_ticker_quote(payload: Any, market: str) -> TickerQuote:
    item = _extract_ticker_item(payload, market)

    bid = _parse_decimal(item.get("bid"), "bid", market)
    ask = _parse_decimal(item.get("ask"), "ask", market)
    last = _parse_decimal(item.get("last"), "last", market)

    if bid <= 0 or ask <= 0 or last <= 0:
        raise BitvavoResponseError("non-positive ticker prices", market=market)

    volume_raw = item.get("volume")
    volume = str(volume_raw) if volume_raw not in (None, "") else None
    volume_quote_raw = item.get("volumeQuote")
    volume_quote = (
        str(volume_quote_raw) if volume_quote_raw not in (None, "") else None
    )

    return TickerQuote(
        market=market,
        bid=str(bid),
        ask=str(ask),
        last=str(last),
        volume=volume,
        volume_quote=volume_quote,
    )


def ticker_quote_to_raw_json(quote: TickerQuote) -> dict[str, str | None]:
    return {
        "market": quote.market,
        "bid": quote.bid,
        "ask": quote.ask,
        "last": quote.last,
        "volume": quote.volume,
        "volumeQuote": quote.volume_quote,
    }
