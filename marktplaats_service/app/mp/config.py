"""Settings. Every value can be overridden with ``MP_*``
environment variables (e.g. ``MP_MIN_GAP_SECONDS=30``).

The number of active focus searches is fixed on purpose (``MAX_FOCUS``): it keeps the load on
marktplaats.nl low for every installation. It cannot be changed with a setting."""

from __future__ import annotations

from dataclasses import dataclass, fields
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

MAX_FOCUS = 5  # active focus searches per installation (whole household), fixed


def _parse_bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_tuple(value: str) -> tuple:
    return tuple(int(part) for part in value.split(",") if part.strip())


@dataclass(frozen=True)
class Settings:
    # Server
    db_path: Path = BASE_DIR / "data" / "marktplaats.db"
    host: str = "0.0.0.0"
    port: int = 5000

    # Search kinds (minutes)
    focus_min_interval: int = 5
    focus_max_interval: int = 60
    focus_default_interval: int = 10
    follow_min_interval: int = 30
    follow_max_interval: int = 1440
    follow_default_interval: int = 30
    max_distance_km: int = 300

    # Request budget: one request at a time, never faster than this.
    min_gap_seconds: float = 20.0
    max_requests_per_hour: int = 150
    jitter: float = 0.2  # +/- 20% on every interval

    # Quiet hours (local time of the machine): intervals are multiplied.
    quiet_start_hour: int = 23
    quiet_end_hour: int = 7
    quiet_factor: float = 4.0

    # "Volgen" searches that find nothing slow down, up to adaptive_max_factor.
    adaptive_after_idle_runs: int = 6
    adaptive_step: float = 0.25
    adaptive_max_factor: float = 4.0

    # How we fetch
    # On: only ask for listings offered since the last successful run. A plain "newest
    # 100" is NOT reliable for busy searches, the window is.
    # A search with at most this many matches at marktplaats.nl is fetched in full on every
    # run: the whole list fits in one page, so nothing can be missed. (The window
    # `offered_since` leaves out some listings altogether, measured 2026-11-15.) Under the
    # page size of 100 so a growing list is still complete until the next run notices.
    full_fetch_max_total: int = 80
    windowed_fetch: bool = True
    window_margin: float = 1.25
    window_max_age_hours: float = 48.0
    full_refresh_hours: float = 24.0
    page_size: int = 100
    max_pages: int = 3
    page_gap_seconds: tuple = (4, 8)

    # Failure handling (minutes)
    feed_backoff_minutes: tuple = (15, 30, 60, 120, 240)
    network_backoff_minutes: tuple = (2, 5, 10, 20, 30)
    global_pause_minutes: tuple = (30, 60, 120, 240, 360)
    global_failure_threshold: int = 3

    # Results
    seen_expire_days: float = 1.0  # seen and not a favourite: gone after 24 hours
    tombstone_days: float = 60.0
    log_days: float = 14.0
    max_results_shown: int = 300

    @classmethod
    def from_env(cls, **overrides) -> "Settings":
        values = {}
        for item in fields(cls):
            raw = os.environ.get("MP_" + item.name.upper())
            if raw is None:
                continue
            default = item.default
            if isinstance(default, bool):
                values[item.name] = _parse_bool(raw)
            elif isinstance(default, int):
                values[item.name] = int(raw)
            elif isinstance(default, float):
                values[item.name] = float(raw)
            elif isinstance(default, tuple):
                values[item.name] = _parse_tuple(raw)
            elif isinstance(default, Path):
                values[item.name] = Path(raw)
            else:
                values[item.name] = raw
        values.update(overrides)
        return cls(**values)
