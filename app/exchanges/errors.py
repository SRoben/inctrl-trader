class BitvavoApiError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        market: str | None = None,
    ) -> None:
        self.status_code = status_code
        self.market = market
        super().__init__(message)


class BitvavoResponseError(Exception):
    def __init__(self, message: str, *, market: str | None = None) -> None:
        self.market = market
        super().__init__(message)
