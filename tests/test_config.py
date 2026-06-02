from app.config import Settings


def test_config_loads_expected_defaults(monkeypatch) -> None:
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+asyncpg://test:test@localhost:5432/test",
    )

    settings = Settings()

    assert settings.app_name == "Inctrl Trader"
    assert settings.environment == "local"
    assert settings.log_level == "INFO"
    assert settings.database_url == "postgresql+asyncpg://test:test@localhost:5432/test"
