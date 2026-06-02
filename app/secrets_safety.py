from typing import Any

from app.exchanges.base import AccountBalance

SECRET_KEYS = frozenset(
    {
        "bitvavo_api_key",
        "bitvavo_api_secret",
        "api_key",
        "api_secret",
        "secret",
        "password",
        "token",
        "ai_api_key",
        "openai_api_key",
        "authorization",
    }
)


def sanitize_mapping(data: dict[str, Any]) -> dict[str, Any]:
    sanitized: dict[str, Any] = {}
    for key, value in data.items():
        if key.lower() in SECRET_KEYS:
            sanitized[key] = "[REDACTED]"
        elif isinstance(value, dict):
            sanitized[key] = sanitize_mapping(value)
        elif isinstance(value, list):
            sanitized[key] = [
                sanitize_mapping(item) if isinstance(item, dict) else item for item in value
            ]
        else:
            sanitized[key] = value
    return sanitized


def sanitize_balances(balances: list[AccountBalance]) -> list[dict[str, str]]:
    return [
        {
            "symbol": balance.symbol,
            "available": balance.available,
            "in_order": balance.in_order,
        }
        for balance in balances
    ]


def contains_secret_material(text: str, secret: str) -> bool:
    if not secret:
        return False
    return secret in text
