from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ExchangeTime:
    exchange: str
    server_time_ms: int


@dataclass(frozen=True)
class TickerQuote:
    market: str
    bid: str
    ask: str
    last: str
    volume: str | None
    volume_quote: str | None = None


@dataclass(frozen=True)
class AccountBalance:
    symbol: str
    available: str
    in_order: str


class ExchangeClient(Protocol):
    async def get_time(self) -> ExchangeTime: ...

    async def get_ticker(self, market: str) -> TickerQuote: ...

    async def get_balances(self) -> list[AccountBalance]: ...
