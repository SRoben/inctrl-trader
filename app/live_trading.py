class LiveTradingDisabledError(Exception):
    """Raised when live trading is attempted while disabled."""


class LiveTradingEngine:
    async def place_order(self, **kwargs: object) -> None:
        raise LiveTradingDisabledError("Live trading is disabled. Paper mode only.")
