import hashlib
import hmac
import time
from typing import Any
from urllib.parse import urljoin

import httpx

from app.config import Settings
from app.exchanges.base import AccountBalance, ExchangeTime, TickerQuote
from app.exchanges.errors import BitvavoApiError
from app.exchanges.parsing import parse_ticker_quote


class BitvavoClient:
    exchange_name = "bitvavo"

    def __init__(self, settings: Settings, http_client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self._http_client = http_client
        self._owns_client = http_client is None

    async def __aenter__(self) -> "BitvavoClient":
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(
                timeout=self._settings.exchange_request_timeout_seconds
            )
        return self

    async def __aexit__(self, *args: object) -> None:
        if self._owns_client and self._http_client is not None:
            await self._http_client.aclose()

    def sign_request(
        self,
        *,
        timestamp_ms: int,
        method: str,
        path: str,
        body: str = "",
    ) -> str:
        message = f"{timestamp_ms}{method.upper()}{path}{body}"
        digest = hmac.new(
            self._settings.bitvavo_api_secret.encode("utf-8"),
            message.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return digest

    def _auth_headers(self, method: str, path: str, body: str = "") -> dict[str, str]:
        timestamp_ms = int(time.time() * 1000)
        signature = self.sign_request(
            timestamp_ms=timestamp_ms,
            method=method,
            path=path,
            body=body,
        )
        return {
            "Bitvavo-Access-Key": self._settings.bitvavo_api_key,
            "Bitvavo-Access-Signature": signature,
            "Bitvavo-Access-Timestamp": str(timestamp_ms),
            "Bitvavo-Access-Window": "10000",
        }

    async def _request(
        self,
        method: str,
        path: str,
        *,
        authenticated: bool = False,
        params: dict[str, Any] | None = None,
        market: str | None = None,
    ) -> Any:
        if self._http_client is None:
            raise RuntimeError("HTTP client not initialized")

        base = self._settings.bitvavo_rest_url.rstrip("/")
        url_path = path if path.startswith("/") else f"/{path}"
        full_url = urljoin(f"{base}/", url_path.lstrip("/"))
        headers: dict[str, str] = {}
        body = ""

        if authenticated:
            signing_path = url_path if url_path.startswith("/v2") else f"/v2{url_path}"
            headers = self._auth_headers(method, signing_path, body)

        try:
            response = await self._http_client.request(
                method,
                full_url,
                params=params,
                headers=headers,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise BitvavoApiError(
                f"Bitvavo HTTP {exc.response.status_code} for {url_path}",
                status_code=exc.response.status_code,
                market=market,
            ) from exc
        except httpx.RequestError as exc:
            raise BitvavoApiError(
                f"Bitvavo request failed for {url_path}: {exc.__class__.__name__}",
                market=market,
            ) from exc

        try:
            return response.json()
        except ValueError as exc:
            raise BitvavoApiError(
                f"Bitvavo returned non-JSON response for {url_path}",
                market=market,
            ) from exc

    async def get_time(self) -> ExchangeTime:
        payload = await self._request("GET", "/time")
        if not isinstance(payload, dict) or "time" not in payload:
            raise BitvavoApiError("invalid time response")
        return ExchangeTime(
            exchange=self.exchange_name,
            server_time_ms=int(payload["time"]),
        )

    async def get_ticker(self, market: str) -> TickerQuote:
        payload = await self._request(
            "GET",
            "/ticker/24h",
            params={"market": market},
            market=market,
        )
        return parse_ticker_quote(payload, market)

    async def get_candles(
        self,
        market: str,
        *,
        interval: str,
        limit: int,
    ) -> list[list]:
        payload = await self._request(
            "GET",
            f"/{market}/candles",
            params={"interval": interval, "limit": limit},
            market=market,
        )
        if not isinstance(payload, list):
            raise BitvavoApiError("invalid candles response", market=market)
        return payload

    async def get_balances(self) -> list[AccountBalance]:
        payload = await self._request("GET", "/balance", authenticated=True)
        if not isinstance(payload, list):
            raise BitvavoApiError("invalid balance response")
        return [
            AccountBalance(
                symbol=item["symbol"],
                available=str(item["available"]),
                in_order=str(item["inOrder"]),
            )
            for item in payload
        ]
