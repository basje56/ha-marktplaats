"""The scheduler: the only thing that talks to marktplaats.nl.

One worker thread, one request at a time, with a minimum pause and an hourly cap.
Failures make a feed wait longer and longer; repeated failures across the whole
system pause everything (the "noodrem"). We never try to get around a block.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import random
import threading
import time
from typing import Callable

from .config import Settings
from .fetcher import FetchError, FetchResult, fetch_feed
from .models import FeedSpec
from .service import Service

log = logging.getLogger("mp.scheduler")

HOUSEKEEPING_EVERY_SECONDS = 600


class Scheduler:
    def __init__(
        self,
        service: Service,
        settings: Settings,
        fetch: Callable[..., FetchResult] = fetch_feed,
        clock: Callable[[], float] = time.time,
        rng: random.Random | None = None,
        sleep: Callable[[float], None] = time.sleep,
        notifier=None,  # optional object with .notify(list[dict]) for new focus results
    ) -> None:
        self.service = service
        self.settings = settings
        self.fetch = fetch
        self.clock = clock
        self.rng = rng or random.Random()
        self.sleep = sleep
        self.notifier = notifier
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_housekeeping = 0.0

    # ----------------------------------------------------------- quiet hours

    def in_quiet_hours(self, now: float) -> bool:
        s = self.settings
        hour = datetime.fromtimestamp(now).hour
        if s.quiet_start_hour == s.quiet_end_hour:
            return False
        if s.quiet_start_hour > s.quiet_end_hour:  # spans midnight
            return hour >= s.quiet_start_hour or hour < s.quiet_end_hour
        return s.quiet_start_hour <= hour < s.quiet_end_hour

    def _quiet_end_ts(self, now: float) -> float:
        dt = datetime.fromtimestamp(now)
        end = dt.replace(hour=self.settings.quiet_end_hour, minute=0, second=0, microsecond=0)
        if end <= dt:
            end += timedelta(days=1)
        return end.timestamp()

    # ------------------------------------------------------------- decisions

    def paused_until(self, now: float) -> float:
        value = float(self.service.get_state("global_pause_until", "0") or 0)
        return value if value > now else 0.0

    def can_request(self, now: float) -> bool:
        if self.paused_until(now):
            return False
        last = self.service.last_request()
        if last is not None and now - last["ts"] < self.settings.min_gap_seconds:
            return False
        return self.service.count_requests_since(now - 3600) < self.settings.max_requests_per_hour

    def is_narrow(self, total: int | None) -> bool:
        """Does the whole search fit in one page? Then a full fetch is complete."""
        return total is not None and total <= self.settings.full_fetch_max_total

    def plan_fetch(self, feed: dict, interval_minutes: int, now: float) -> tuple[str, datetime | None]:
        """Full fetch, or a window (``offered_since``) based on the time since the last
        *successful* run, never on the configured interval alone.

        The window is only for broad searches: it misses some listings altogether, so a
        narrow search (known from the last full fetch) is always fetched in full."""
        s = self.settings
        if self.is_narrow(feed.get("total_results")):
            return "full", None
        last = feed["last_success_at"]
        last_full = feed["last_full_at"]
        full = (
            not s.windowed_fetch
            or bool(feed["force_full"])
            or last is None
            or last_full is None
            or now - last > s.window_max_age_hours * 3600
            or now - last_full > s.full_refresh_hours * 3600
        )
        if full:
            return "full", None
        window = max(now - last, interval_minutes * 60) * s.window_margin
        return "window", datetime.fromtimestamp(now - window, timezone.utc)

    def next_due(self, now: float, searches: list[dict], idle_runs: int) -> float:
        s = self.settings
        base = min(item["interval_minutes"] for item in searches) * 60
        factor = 1.0
        if all(item["kind"] == "follow" for item in searches) and idle_runs > s.adaptive_after_idle_runs:
            factor *= min(
                s.adaptive_max_factor,
                1.0 + (idle_runs - s.adaptive_after_idle_runs) * s.adaptive_step,
            )
        quiet = self.in_quiet_hours(now)
        if quiet:
            factor *= s.quiet_factor
        due = now + base * factor * self.rng.uniform(1 - s.jitter, 1 + s.jitter)
        if quiet:
            # Do not oversleep the end of the quiet hours.
            due = min(due, self._quiet_end_ts(now) + self.rng.uniform(0, base))
        return due

    # --------------------------------------------------------------- running

    def run_once(self) -> bool:
        """Fetch at most one due feed. Returns True if a request was attempted."""
        now = self.clock()
        if not self.can_request(now):
            return False
        feed = self.service.due_feed(now)
        if feed is None:
            return False
        searches = self.service.feed_searches(feed["id"])
        if not searches:
            return False

        interval = min(item["interval_minutes"] for item in searches)
        mode, since = self.plan_fetch(feed, interval, now)
        spec = FeedSpec(
            query=feed["query"], zip_code=feed["zip_code"], distance_km=feed["distance_km"],
            price_min=feed["price_min"], price_max=feed["price_max"], filters=feed.get("filters"),
        )
        started = time.monotonic()
        try:
            result = self._fetch(spec, since)
            if mode == "full" and self.settings.windowed_fetch and not self.is_narrow(result.total):
                # Broad search: the first 100 are not the newest, so add the recent window.
                result = self._add_recent_window(spec, result, interval, now)
        except FetchError as err:
            self._on_failure(feed, mode, err, int((time.monotonic() - started) * 1000))
            return True
        except Exception as err:  # noqa: BLE001 - never let a bug kill the thread
            log.exception("Unexpected error while fetching feed %s", feed["id"])
            self._on_failure(
                feed, mode, FetchError("bad_response", f"Interne fout: {type(err).__name__}: {err}"),
                int((time.monotonic() - started) * 1000),
            )
            return True
        self._on_success(feed, searches, mode, now, result, int((time.monotonic() - started) * 1000))
        return True

    def _fetch(self, spec: FeedSpec, since: datetime | None) -> FetchResult:
        s = self.settings
        return self.fetch(
            spec, since, page_size=s.page_size, max_pages=s.max_pages,
            page_gap_seconds=s.page_gap_seconds, sleep=self.sleep, rng=self.rng,
        )

    def _add_recent_window(self, spec: FeedSpec, result: FetchResult, interval_minutes: int,
                           now: float) -> FetchResult:
        """A full fetch is "the first 100", which for busy searches is not the newest.
        Add the same recent window a regular run would use, so a new search starts with
        everything recent as seen and does not announce it a moment later (and the daily
        full check also catches what the windows missed)."""
        s = self.settings
        self.sleep(self.rng.uniform(*s.page_gap_seconds))
        since = datetime.fromtimestamp(now - interval_minutes * 60 * s.window_margin, timezone.utc)
        recent = self._fetch(spec, since)
        known = {item.id for item in result.listings}
        return FetchResult(
            listings=result.listings + [item for item in recent.listings if item.id not in known],
            requests=result.requests + recent.requests,
            truncated=recent.truncated,
            total=result.total,  # the full fetch's total, not the window's
        )

    def _on_success(self, feed: dict, searches: list[dict], mode: str, started_at: float,
                    result: FetchResult, duration_ms: int) -> None:
        new_focus_results: list[dict] = []
        new_count = self.service.ingest(feed["id"], result.listings, mode, started_at, new_focus_results)
        if self.notifier is not None and new_focus_results:
            self.notifier.notify(new_focus_results)
        idle_runs = 0 if new_count else feed["idle_runs"] + 1
        finished = self.clock()
        self.service.record_success(
            feed["id"], started_at, mode, self.next_due(finished, searches, idle_runs), idle_runs,
            result.total,
        )
        self.service.log_request(
            finished, feed["id"], mode, "ok_truncated" if result.truncated else "ok", 200,
            len(result.listings), result.requests, duration_ms,
        )
        self.service.set_state("global_fail_count", "0")
        self.service.set_state("global_pause_level", "0")

    def _on_failure(self, feed: dict, mode: str, err: FetchError, duration_ms: int) -> None:
        s = self.settings
        finished = self.clock()
        steps = s.network_backoff_minutes if err.category == "network" else s.feed_backoff_minutes
        fail_count = feed["fail_count"] + 1
        minutes = steps[min(fail_count - 1, len(steps) - 1)]
        self.service.record_failure(feed["id"], err.category, str(err), finished + minutes * 60)
        self.service.log_request(
            finished, feed["id"], mode, err.category, err.http_status, None, 1, duration_ms
        )
        log.warning("Feed %s failed (%s): %s; waiting %s min", feed["id"], err.category, err, minutes)

        if err.category == "network":
            return  # our own connection: not a reason to stop talking to marktplaats
        count = int(self.service.get_state("global_fail_count", "0") or 0) + 1
        if count >= s.global_failure_threshold:
            level = int(self.service.get_state("global_pause_level", "0") or 0) + 1
            pause = s.global_pause_minutes[min(level - 1, len(s.global_pause_minutes) - 1)]
            self.service.set_state("global_pause_until", str(finished + pause * 60))
            self.service.set_state(
                "global_pause_reason",
                f"Noodrem: {s.global_failure_threshold} fouten achter elkaar (laatste: {err.category})",
            )
            self.service.set_state("global_pause_level", str(level))
            self.service.set_state("global_fail_count", "0")
            log.error("Emergency stop for %s min after %s failures", pause, count)
        else:
            self.service.set_state("global_fail_count", str(count))

    # ---------------------------------------------------------------- thread

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="mp-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)

    def describe(self) -> dict:
        now = self.clock()
        return {
            "running": bool(self._thread and self._thread.is_alive()),
            "in_quiet_hours": self.in_quiet_hours(now),
        }

    def _loop(self) -> None:
        while not self._stop.is_set():
            made = False
            try:
                made = self.run_once()
                if self.clock() - self._last_housekeeping > HOUSEKEEPING_EVERY_SECONDS:
                    self._last_housekeeping = self.clock()
                    self.service.housekeeping()
            except Exception:  # noqa: BLE001
                log.exception("Scheduler loop error")
            self._stop.wait(0.5 if made else 2.0)
