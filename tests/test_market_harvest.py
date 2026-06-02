from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.asset_universe import AssetUniverse
from app.exchanges.bitvavo import BitvavoClient
from app.exchanges.errors import BitvavoApiError, BitvavoResponseError
from app.exchanges.parsing import parse_ticker_quote
from app.main import app
from app.market_data import count_market_snapshots, harvest_market_snapshots
from app.models import MarketSnapshot


def _settings(**overrides: object):
    from app.config import Settings

    base = {
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "asset_whitelist": "BTC-EUR",
    }
    base.update(overrides)
    return Settings(**base)


def test_parse_ticker_quote_with_volume_quote() -> None:
    quote = parse_ticker_quote(
        {
            "market": "BTC-EUR",
            "bid": "90000",
            "ask": "90100",
            "last": "90050",
            "volume": "50",
            "volumeQuote": "4500000",
        },
        "BTC-EUR",
    )
    assert quote.volume_quote == "4500000"


def test_parse_ticker_quote_from_list() -> None:
    quote = parse_ticker_quote(
        [
            {
                "market": "BTC-EUR",
                "bid": "100.0",
                "ask": "101.0",
                "last": "100.5",
                "volume": "12.5",
            }
        ],
        "BTC-EUR",
    )
    assert quote.bid == "100.0"
    assert quote.ask == "101.0"
    assert quote.last == "100.5"


def test_malformed_ticker_response_is_rejected() -> None:
    with pytest.raises(BitvavoResponseError):
        parse_ticker_quote({"bid": "1", "ask": "2"}, "BTC-EUR")


@pytest.mark.asyncio
async def test_successful_market_harvest_with_mocked_bitvavo(db_session) -> None:
    settings = _settings()
    universe = AssetUniverse(markets=("BTC-EUR",), excluded_stablecoins=())
    client = AsyncMock(spec=BitvavoClient)
    client.get_ticker = AsyncMock(
        return_value=MagicMock(
            market="BTC-EUR",
            bid="100",
            ask="101",
            last="100.5",
            volume="10",
        )
    )

    before = await count_market_snapshots(db_session)
    result = await harvest_market_snapshots(
        db_session,
        settings,
        client,
        universe=universe,
    )

    assert result.stored == 1
    assert result.skipped == ()
    after = await count_market_snapshots(db_session)
    assert after == before + 1

    row = await db_session.scalar(
        select(MarketSnapshot).where(MarketSnapshot.market == "BTC-EUR")
    )
    assert row is not None
    assert row.bid == Decimal("100")
    assert row.raw_json["last"] == "100.5"


@pytest.mark.asyncio
async def test_exchange_failure_returns_controlled_error(db_session, monkeypatch) -> None:
    from app.database import get_session

    async def override_get_session():
        yield db_session

    app.dependency_overrides[get_session] = override_get_session

    mock_client = AsyncMock(spec=BitvavoClient)
    mock_client.get_ticker = AsyncMock(
        side_effect=BitvavoApiError("Bitvavo HTTP 503 for /ticker/24h", status_code=503)
    )
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    monkeypatch.setattr("app.trading_routes.BitvavoClient", lambda settings: mock_client)

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.post("/market/harvest/run")

        assert response.status_code == 503
        body = response.json()
        assert body["status"] == "failed"
        assert body["stored"] == 0
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_no_fake_snapshots_stored_on_failure(db_session) -> None:
    settings = _settings()
    universe = AssetUniverse(markets=("BTC-EUR",), excluded_stablecoins=())
    client = AsyncMock(spec=BitvavoClient)
    client.get_ticker = AsyncMock(
        side_effect=BitvavoApiError("Bitvavo HTTP 503 for /ticker/24h", status_code=503)
    )

    before = await count_market_snapshots(db_session)

    from app.market_data import MarketHarvestError

    with pytest.raises(MarketHarvestError):
        await harvest_market_snapshots(
            db_session,
            settings,
            client,
            universe=universe,
        )

    after = await count_market_snapshots(db_session)
    assert after == before


@pytest.mark.asyncio
async def test_bitvavo_client_maps_http_error_to_api_error() -> None:
    settings = _settings()
    request = httpx.Request("GET", "https://api.bitvavo.com/v2/ticker/24h")
    response = httpx.Response(404, request=request)
    http_client = AsyncMock()
    http_client.request = AsyncMock(
        side_effect=httpx.HTTPStatusError("not found", request=request, response=response)
    )

    client = BitvavoClient(settings, http_client=http_client)
    with pytest.raises(BitvavoApiError) as exc_info:
        await client.get_ticker("BTC-EUR")

    assert exc_info.value.status_code == 404
