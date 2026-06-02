import time
from dataclasses import dataclass

from app.config import Settings
from app.exchanges.bitvavo import BitvavoClient


@dataclass(frozen=True)
class ClockStatus:
    ok: bool
    drift_ms: int
    local_time_ms: int
    exchange_time_ms: int
    reason: str


async def check_clock_drift(settings: Settings, client: BitvavoClient) -> ClockStatus:
    local_before = int(time.time() * 1000)
    exchange_time = await client.get_time()
    local_after = int(time.time() * 1000)
    local_mid = (local_before + local_after) // 2
    drift_ms = abs(local_mid - exchange_time.server_time_ms)
    ok = drift_ms <= settings.max_clock_drift_ms
    return ClockStatus(
        ok=ok,
        drift_ms=drift_ms,
        local_time_ms=local_mid,
        exchange_time_ms=exchange_time.server_time_ms,
        reason="ok" if ok else "clock_drift_exceeded",
    )
