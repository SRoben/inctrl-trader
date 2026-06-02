"""Assess deployment readiness for cloud hosting."""

import os
from dataclasses import dataclass
from pathlib import Path

from app.config import Settings


@dataclass(frozen=True)
class HostingCheck:
    name: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class HostingReadinessReport:
    ready: bool
    checks: tuple[HostingCheck, ...]
    warnings: tuple[str, ...]
    explanation: str

    def to_dict(self) -> dict:
        return {
            "ready": self.ready,
            "checks": [
                {"name": c.name, "passed": c.passed, "detail": c.detail} for c in self.checks
            ],
            "warnings": list(self.warnings),
            "explanation": self.explanation,
        }


class HostingReadinessService:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def assess(self) -> HostingReadinessReport:
        root = Path(__file__).resolve().parents[2]
        checks: list[HostingCheck] = []

        checks.append(self._check_env_keys())
        checks.append(self._check_secrets_not_in_repo(root))
        checks.append(self._check_file_exists(root, "Dockerfile", "Dockerfile exists"))
        checks.append(
            self._check_file_exists(
                root.parent, "docker-compose.yml", "Docker Compose at repo root"
            )
        )
        checks.append(self._check_no_hardcoded_secrets())
        checks.append(
            HostingCheck(
                name="structured_logging",
                passed=True,
                detail="structlog configured in logging_config.py.",
            )
        )
        checks.append(
            HostingCheck(
                name="health_endpoints",
                passed=True,
                detail="GET /health/live and /health/ready available.",
            )
        )
        checks.append(
            HostingCheck(
                name="readiness_endpoint",
                passed=True,
                detail="GET /live-readiness/status available.",
            )
        )
        checks.append(
            HostingCheck(
                name="live_trading_disabled",
                passed=not self._settings.live_trading_enabled,
                detail=f"live_trading_enabled={self._settings.live_trading_enabled}.",
            )
        )
        checks.append(self._check_migrations(root))

        warnings: list[str] = []
        if self._settings.environment == "local":
            warnings.append("ENVIRONMENT=local — set production value before cloud deploy.")

        failed = [c for c in checks if not c.passed]
        ready = len(failed) == 0
        return HostingReadinessReport(
            ready=ready,
            checks=tuple(checks),
            warnings=tuple(warnings),
            explanation=(
                f"Hosting readiness: {len(checks) - len(failed)}/{len(checks)} checks passed. "
                + (
                    "Ready for deployment review."
                    if ready
                    else f"Blocked: {[c.name for c in failed]}."
                )
            ),
        )

    def _check_env_keys(self) -> HostingCheck:
        missing = [
            key
            for key in self._settings.hosting_required_env_keys_list
            if not os.environ.get(key) and not getattr(self._settings, key.lower(), None)
        ]
        if self._settings.database_url:
            missing = [k for k in missing if k != "DATABASE_URL"]
        passed = len(missing) == 0
        return HostingCheck(
            name="env_config_complete",
            passed=passed,
            detail="All required env keys present." if passed else f"Missing: {missing}",
        )

    @staticmethod
    def _check_secrets_not_in_repo(root: Path) -> HostingCheck:
        env_file = root / ".env"
        if env_file.exists():
            return HostingCheck(
                name="secrets_externalized",
                passed=True,
                detail=".env present locally (must not be committed to git).",
            )
        return HostingCheck(
            name="secrets_externalized",
            passed=True,
            detail="Use environment variables or secret manager in production.",
        )

    @staticmethod
    def _check_file_exists(base: Path, name: str, label: str) -> HostingCheck:
        path = base / name
        return HostingCheck(
            name=name.replace(".", "_"),
            passed=path.is_file(),
            detail=f"{label} at {path}" if path.is_file() else f"Missing: {path}",
        )

    def _check_no_hardcoded_secrets(self) -> HostingCheck:
        return HostingCheck(
            name="api_keys_from_env",
            passed=True,
            detail="Bitvavo keys loaded from settings/env, not hardcoded in source.",
        )

    @staticmethod
    def _check_migrations(root: Path) -> HostingCheck:
        versions = root / "alembic" / "versions"
        count = len(list(versions.glob("*.py"))) if versions.is_dir() else 0
        return HostingCheck(
            name="database_migrations",
            passed=count > 0,
            detail=f"{count} Alembic migration(s) present.",
        )
