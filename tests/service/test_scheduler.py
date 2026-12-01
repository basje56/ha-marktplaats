from dataclasses import replace
from datetime import datetime, timezone

import pytest

from conftest import NOON, make_listing
from mp.config import Settings
from mp.fetcher import FetchError, FetchResult
from mp.scheduler import Scheduler

MIN = 60


class FakeFetch:
    """Records calls and plays back results / errors."""

    def __init__(self):
        self.calls = []
        self.listings = [make_listing("m1")]
        self.window_listings = None  # returned for windowed calls when set
        self.total = 5000  # what marktplaats.nl reports for the whole search
        self.window_total = 7  # ... and for a window: only that period
        self.error = None
        self.errors = []  # consumed first, one per call

    def __call__(self, spec, since=None, **kw):
        self.calls.append((spec, since))
        error = self.errors.pop(0) if self.errors else self.error
        if error is not None:
            raise error
        windowed = since is not None and self.window_listings is not None
        return FetchResult(
            listings=list(self.window_listings if windowed else self.listings), requests=1,
            total=self.window_total if since is not None else self.total,
        )


@pytest.fixture
def fetch():
    return FakeFetch()


@pytest.fixture
def make(service, settings, clock, rng, fetch):
    def _make(**overrides):
        cfg = replace(settings, **overrides)
        service.settings = cfg
        return Scheduler(service, cfg, fetch=fetch, clock=clock, rng=rng, sleep=lambda _s: None)
    return _make


@pytest.fixture
def sched(make):
    # Most tests are about budget and back-off, not about the window: one request per run.
    return make(windowed_fetch=False)


def search(service, user, query="fiets", **kw):
    return service.create_search(user["id"], {"query": query, "all_nl": True, "kind": "follow", **kw})


def feed(service, feed_id=None):
    with service.db.tx() as conn:
        sql = "SELECT * FROM feeds" + (" WHERE id = ?" if feed_id else " ORDER BY id")
        rows = conn.execute(sql, (feed_id,) if feed_id else ()).fetchall()
    return dict(rows[0]) if feed_id else [dict(r) for r in rows]


def run_until_due(sched, clock, service):
    """Advance time to the next due feed and run it."""
    clock.advance(31)  # beyond the minimum gap
    return sched.run_once()


# ----------------------------------------------------------- the happy path

def test_fetches_a_due_feed_once_and_schedules_the_next_run(service, user, sched, clock, fetch):
    search(service, user, interval_minutes=60)
    assert sched.run_once() is True
    assert len(fetch.calls) == 1
    f = feed(service)[0]
    assert f["last_success_at"] == NOON and f["last_status"] == "ok" and f["force_full"] == 0
    assert NOON + 0.8 * 3600 <= f["next_due_at"] <= NOON + 1.2 * 3600
    assert sched.run_once() is False  # not due again


def test_the_first_fetch_of_a_search_is_a_baseline(service, user, sched):
    s = search(service, user)
    sched.run_once()
    state = service.get_search(user["id"], s["id"])
    assert state["visible"] == 1 and state["unseen"] == 0


def test_jitter_stays_within_bounds(service, user, make, clock):
    sched = make()
    searches = [{"interval_minutes": 10, "kind": "focus"}]
    dues = {sched.next_due(NOON, searches, 0) - NOON for _ in range(200)}
    assert len(dues) > 50  # it really varies
    assert all(8 * MIN <= d <= 12 * MIN for d in dues)


def test_the_shortest_interval_of_a_shared_feed_wins(service, user, sched):
    anna = service.create_user("Anna")
    search(service, user, interval_minutes=240)
    search(service, anna, interval_minutes=30)
    sched.run_once()
    next_due = feed(service)[0]["next_due_at"] - NOON
    assert 0.8 * 30 * MIN <= next_due <= 1.2 * 30 * MIN


# ----------------------------------------------------------------- the budget

def test_never_two_requests_within_the_minimum_gap(service, user, sched, clock, fetch):
    search(service, user, "a")
    search(service, user, "b")
    assert sched.run_once() is True
    clock.advance(10)
    assert sched.run_once() is False  # second feed is due but 10 s < 20 s
    clock.advance(11)
    assert sched.run_once() is True
    assert len(fetch.calls) == 2


def test_requests_are_sequential_one_per_run(service, user, sched, clock, fetch):
    for name in "abc":
        search(service, user, name)
    assert sched.run_once() is True
    assert len(fetch.calls) == 1


def test_hourly_cap(service, user, make, clock, fetch):
    sched = make(max_requests_per_hour=2, min_gap_seconds=1, windowed_fetch=False)
    for name in "abc":
        search(service, user, name)
    for _ in range(2):
        assert sched.run_once()
        clock.advance(5)
    assert sched.run_once() is False
    clock.advance(3600)
    assert sched.run_once() is True


def test_paused_searches_are_not_fetched(service, user, sched, fetch):
    s = search(service, user)
    service.update_search(user["id"], s["id"], {"active": False})
    assert sched.run_once() is False and fetch.calls == []


def test_a_check_request_makes_the_feed_due_now(service, user, sched, clock, fetch):
    s = search(service, user, interval_minutes=240)
    sched.run_once()
    clock.advance(60)
    assert sched.run_once() is False
    service.request_check(user["id"], s["id"])
    assert sched.run_once() is True


# ------------------------------------------------------- quiet hours, adaptive

def test_quiet_hours_slow_things_down(service, user, make):
    sched = make()
    night = datetime(2026, 1, 6, 2, 0).timestamp()
    assert sched.in_quiet_hours(night) and not sched.in_quiet_hours(NOON)
    due = sched.next_due(night, [{"interval_minutes": 10, "kind": "focus"}], 0) - night
    assert 0.8 * 40 * MIN <= due <= 1.2 * 40 * MIN


def test_quiet_hours_do_not_oversleep_the_morning(service, user, make):
    sched = make()
    almost_morning = datetime(2026, 1, 6, 6, 50).timestamp()
    due = sched.next_due(almost_morning, [{"interval_minutes": 10, "kind": "focus"}], 0) - almost_morning
    assert due <= 10 * MIN + 10 * MIN  # 10 minutes to 07:00 plus at most one interval


def test_quiet_hours_can_be_switched_off(service, user, make):
    sched = make(quiet_start_hour=0, quiet_end_hour=0)
    assert not sched.in_quiet_hours(datetime(2026, 1, 6, 2, 0).timestamp())


def test_quiet_hours_that_do_not_span_midnight(service, user, make):
    sched = make(quiet_start_hour=13, quiet_end_hour=15)
    assert sched.in_quiet_hours(datetime(2026, 1, 6, 14, 0).timestamp())
    assert not sched.in_quiet_hours(datetime(2026, 1, 6, 16, 0).timestamp())


def test_idle_follow_searches_slow_down_but_focus_searches_do_not(service, user, make):
    sched = make()
    follow = [{"interval_minutes": 30, "kind": "follow"}]
    focus = [{"interval_minutes": 10, "kind": "focus"}]
    mixed = follow + focus
    assert 0.8 * 30 * MIN <= sched.next_due(NOON, follow, 6) - NOON <= 1.2 * 30 * MIN
    # 10 idle runs: 4 beyond the threshold of 6 -> x2
    assert 0.8 * 60 * MIN <= sched.next_due(NOON, follow, 10) - NOON <= 1.2 * 60 * MIN
    # capped at x4
    assert sched.next_due(NOON, follow, 500) - NOON <= 1.2 * 120 * MIN
    assert 0.8 * 10 * MIN <= sched.next_due(NOON, focus, 500) - NOON <= 1.2 * 10 * MIN
    assert sched.next_due(NOON, mixed, 500) - NOON <= 1.2 * 10 * MIN


def test_finding_something_resets_the_slowdown(service, user, sched, clock, fetch):
    search(service, user)
    sched.run_once()  # baseline
    for n in range(3):
        clock.advance(2 * 3600)
        sched.run_once()
    assert feed(service)[0]["idle_runs"] == 4  # baseline + 3 idle runs
    fetch.listings = [make_listing("m1"), make_listing("new")]
    clock.advance(2 * 3600)
    sched.run_once()
    assert feed(service)[0]["idle_runs"] == 0


# ------------------------------------------------------- full fetch vs window

def planned(sched, f, interval=10, now=NOON):
    return sched.plan_fetch(f, interval, now)


def window_feed(**kw):
    base = {"last_success_at": NOON - 5 * MIN, "last_full_at": NOON - 3600, "force_full": 0}
    base.update(kw)
    return base


def test_window_is_on_by_default_and_can_be_switched_off(make):
    assert planned(make(), window_feed())[0] == "window"
    assert planned(make(windowed_fetch=False), window_feed())[0] == "full"


def test_window_is_based_on_the_last_success_with_a_margin(make):
    sched = make(windowed_fetch=True)
    # 5 minutes since last success, interval 10 -> max(5, 10) * 1.25 = 12.5 min
    mode, since = planned(sched, window_feed())
    assert mode == "window"
    assert since == datetime.fromtimestamp(NOON - 12.5 * MIN, timezone.utc)
    # After an outage of 30 minutes the window grows: 30 * 1.25 = 37.5 min
    mode, since = planned(sched, window_feed(last_success_at=NOON - 30 * MIN))
    assert since == datetime.fromtimestamp(NOON - 37.5 * MIN, timezone.utc)


@pytest.mark.parametrize(
    "override",
    [
        {"force_full": 1},
        {"last_success_at": None},
        {"last_full_at": None},
        {"last_success_at": NOON - 49 * 3600},
        {"last_full_at": NOON - 25 * 3600},
    ],
)
def test_full_fetch_when_needed(make, override):
    sched = make(windowed_fetch=True)
    assert planned(sched, window_feed(**override))[0] == "full"


def test_a_new_search_on_an_existing_feed_forces_a_full_fetch(service, user, make, clock, fetch):
    sched = make(windowed_fetch=True)
    anna = service.create_user("Anna")
    search(service, user, interval_minutes=30)
    sched.run_once()  # full + recent window (calls 0 and 1)
    clock.advance(31 * MIN)
    sched.run_once()  # window (call 2)
    assert fetch.calls[2][1] is not None

    search(service, anna, interval_minutes=30)  # joins the same feed
    clock.advance(31 * MIN)
    sched.run_once()
    assert fetch.calls[3][1] is None  # full, so Anna gets her baseline


# --------------------------------------------- baseline = snapshot + recent window

def test_a_full_fetch_also_asks_for_the_recent_window(service, user, make, clock, fetch):
    sched = make()  # window on
    search(service, user, interval_minutes=40)
    sched.run_once()
    assert [since is None for _spec, since in fetch.calls] == [True, False]
    expected = datetime.fromtimestamp(NOON - 40 * MIN * 1.25, timezone.utc)
    assert fetch.calls[1][1] == expected
    assert service.status(clock.t)["requests_last_hour"] == 2  # both requests are counted


def test_no_second_request_when_the_window_is_off(service, user, make, fetch):
    sched = make(windowed_fetch=False)
    search(service, user)
    sched.run_once()
    assert len(fetch.calls) == 1


def test_a_new_search_does_not_announce_what_was_recent_at_creation(service, user, make, clock, fetch):
    """For a busy search the first 100 are not the newest: the recent window must be
    part of the baseline, or the next run would announce it as new."""
    sched = make()
    fetch.listings = [make_listing("m1"), make_listing("m2")]
    fetch.window_listings = [make_listing("m10"), make_listing("m11")]
    s = search(service, user, interval_minutes=30)
    sched.run_once()
    state = service.get_search(user["id"], s["id"])
    assert state["visible"] == 4 and state["unseen"] == 0

    clock.advance(31 * MIN)
    fetch.window_listings = [make_listing("m11"), make_listing("m12")]  # overlap + one really new
    sched.run_once()
    state = service.get_search(user["id"], s["id"])
    assert state["unseen"] == 1
    results = service.list_results(user["id"], s["id"])
    assert results[0]["listing_id"] == "m12" and results[0]["is_new"]


def test_the_daily_full_check_catches_what_the_windows_missed(service, user, make, clock, fetch):
    sched = make()
    fetch.listings = [make_listing("a")]
    fetch.window_listings = []
    s = search(service, user, interval_minutes=30)
    sched.run_once()
    assert service.get_search(user["id"], s["id"])["unseen"] == 0

    clock.advance(25 * 3600)  # more than a day: full again
    fetch.listings = [make_listing("a"), make_listing("missed")]
    fetch.window_listings = []
    sched.run_once()
    assert fetch.calls[-2][1] is None  # the full fetch
    assert service.get_search(user["id"], s["id"])["unseen"] == 1


def test_the_total_at_marktplaats_comes_from_full_fetches_only(service, user, make, clock, fetch):
    sched = make()
    s = search(service, user, interval_minutes=30)
    assert service.get_search(user["id"], s["id"])["total_results"] is None

    sched.run_once()  # full + recent window: the window's count (7) must not win
    state = service.get_search(user["id"], s["id"])
    assert state["total_results"] == 5000 and state["broad"]

    clock.advance(31 * MIN)
    sched.run_once()  # plain window run: total stays
    assert service.get_search(user["id"], s["id"])["total_results"] == 5000

    fetch.total = 60
    clock.advance(25 * 3600)
    sched.run_once()  # the daily full check refreshes it
    state = service.get_search(user["id"], s["id"])
    assert state["total_results"] == 60 and not state["broad"]


def test_every_full_run_updates_the_total_when_the_window_is_off(service, user, make, clock, fetch):
    sched = make(windowed_fetch=False)
    s = search(service, user, interval_minutes=30)
    sched.run_once()
    fetch.total = 150
    clock.advance(31 * MIN)
    sched.run_once()
    assert service.get_search(user["id"], s["id"])["total_results"] == 150


# ------------------------------------------- narrow searches: always the full list
#
# Measured on 2026-11-15: the window (offered_since) leaves out some listings altogether
# (a Sansui amplifier posted that day was in no window, not even one of 96 hours), while the
# plain list of a search with fewer than 100 matches is complete. So a narrow search must
# never depend on the window.

def test_a_narrow_search_fetches_the_full_list_every_time(service, user, make, clock, fetch):
    sched = make()  # window on
    fetch.total = 40
    search(service, user, interval_minutes=30)
    sched.run_once()
    assert [since is None for _spec, since in fetch.calls] == [True]  # no extra recent window either
    clock.advance(31 * MIN)
    sched.run_once()
    assert [since is None for _spec, since in fetch.calls] == [True, True]


def test_a_narrow_search_finds_a_listing_that_the_window_never_returns(service, user, make, clock, fetch):
    """The bug: a new listing in the full list but absent from every window was never seen."""
    sched = make()
    fetch.total = 40
    fetch.window_listings = []  # whatever the window says, it returns nothing
    fetch.listings = [make_listing("m1"), make_listing("m2")]
    s = search(service, user, kind="focus", interval_minutes=10)
    sched.run_once()
    assert service.get_search(user["id"], s["id"])["unseen"] == 0  # baseline

    fetch.listings = [make_listing("m1"), make_listing("m2"), make_listing("m3")]
    clock.advance(11 * MIN)
    sched.run_once()
    state = service.get_search(user["id"], s["id"])
    assert state["unseen"] == 1 and state["total_results"] == 40 and not state["broad"]
    assert [r["listing_id"] for r in service.list_results(user["id"], s["id"])][0] == "m3"


def test_a_broad_search_keeps_using_the_window(service, user, make, clock, fetch):
    sched = make()
    fetch.total = 5000
    fetch.window_listings = []
    search(service, user, interval_minutes=30)
    sched.run_once()  # full + recent window
    clock.advance(31 * MIN)
    sched.run_once()  # a plain window
    assert [since is None for _spec, since in fetch.calls] == [True, False, False]
    assert service.get_search(user["id"], 1)["broad"]


def test_the_narrow_limit(make):
    sched = make()
    assert sched.is_narrow(0) and sched.is_narrow(80)
    assert not sched.is_narrow(81) and not sched.is_narrow(None)
    feed_dict = window_feed(total_results=80)
    assert planned(sched, feed_dict)[0] == "full"
    assert planned(sched, window_feed(total_results=81))[0] == "window"
    assert planned(sched, window_feed(total_results=None))[0] == "window"


def test_a_search_that_grows_beyond_the_limit_switches_to_the_window(service, user, make, clock, fetch):
    sched = make()
    fetch.total = 70
    search(service, user, interval_minutes=30)
    sched.run_once()
    clock.advance(31 * MIN)
    sched.run_once()
    assert [since is None for _spec, since in fetch.calls] == [True, True]  # narrow: full every time

    fetch.total = 150  # the next full fetch notices that it grew ...
    clock.advance(31 * MIN)
    sched.run_once()
    fetch.window_listings = []
    clock.advance(31 * MIN)
    sched.run_once()  # ... and from then on it is broad: window
    assert fetch.calls[-1][1] is not None


def test_a_failing_recent_window_fails_the_whole_run(service, user, make, clock, fetch):
    sched = make()
    s = search(service, user)
    fetch.errors = [None, FetchError("blocked", "HTTP 429", 429)]  # full ok, window blocked
    sched.run_once()
    assert feed(service)[0]["last_status"] == "blocked"
    assert service.get_search(user["id"], s["id"])["visible"] == 0  # nothing half-ingested


# -------------------------------------------------------------------- failures

def test_back_off_grows_per_feed_and_resets_after_a_success(service, user, sched, clock, fetch):
    search(service, user)
    fetch.error = FetchError("server", "HTTP 503", 503)
    expected = [15, 30, 60, 120, 240, 240]
    for minutes in expected:
        clock.advance(1)
        clock.t = max(clock.t, feed(service)[0]["backoff_until"] or clock.t)
        assert sched.run_once() is True
        f = feed(service)[0]
        assert f["backoff_until"] - clock.t == pytest.approx(minutes * MIN, abs=1)
        assert f["last_status"] == "server"
        sched.service.set_state("global_pause_until", "0")  # keep the emergency stop out of this test
        sched.service.set_state("global_fail_count", "0")
    fetch.error = None
    clock.advance(241 * MIN)
    assert sched.run_once() is True
    f = feed(service)[0]
    assert f["fail_count"] == 0 and f["backoff_until"] is None and f["last_status"] == "ok"


def test_a_feed_in_back_off_is_left_alone(service, user, sched, clock, fetch):
    search(service, user)
    fetch.error = FetchError("blocked", "HTTP 429", 429)
    sched.run_once()
    fetch.error = None
    clock.advance(10 * MIN)
    assert sched.run_once() is False
    clock.advance(6 * MIN)
    assert sched.run_once() is True


def test_network_errors_use_short_back_off_and_never_trigger_the_emergency_stop(service, user, make, clock, fetch):
    sched = make(global_failure_threshold=1)
    search(service, user)
    fetch.error = FetchError("network", "offline")
    sched.run_once()
    f = feed(service)[0]
    assert f["backoff_until"] - clock.t == pytest.approx(2 * MIN, abs=1)
    assert sched.paused_until(clock.t) == 0


def test_emergency_stop_after_consecutive_failures(service, user, sched, clock, fetch):
    for name in ("a", "b", "c", "d"):
        search(service, user, name)
    fetch.error = FetchError("blocked", "HTTP 429", 429)
    for _ in range(3):
        assert sched.run_once() is True
        clock.advance(25)
    assert sched.paused_until(clock.t) > clock.t
    assert sched.run_once() is False  # everything is paused, even the 4th feed
    assert "Noodrem" in service.status(clock.t)["pause_reason"]
    assert service.status(clock.t)["paused_until"] is not None

    clock.advance(31 * MIN)  # pause over
    fetch.error = None
    assert sched.run_once() is True
    assert service.status(clock.t)["paused_until"] is None


def test_the_emergency_stop_escalates_and_a_success_resets_it(service, user, sched, clock, fetch):
    for name in "abcdefg":
        search(service, user, name)
    fetch.error = FetchError("blocked", "HTTP 429", 429)

    def trip():
        for _ in range(3):
            clock.advance(25)
            assert sched.run_once() is True
        return sched.paused_until(clock.t) - clock.t

    assert trip() == pytest.approx(30 * MIN, abs=60)
    clock.advance(31 * MIN)
    assert trip() == pytest.approx(60 * MIN, abs=60)  # second time: longer

    clock.advance(61 * MIN)
    fetch.error = None
    assert sched.run_once() is True
    assert service.get_state("global_pause_level") == "0"


def test_a_success_in_between_prevents_the_emergency_stop(service, user, sched, clock, fetch):
    for name in ("a", "b", "c", "d"):
        search(service, user, name)
    fetch.errors = [FetchError("blocked", "x", 429), FetchError("blocked", "x", 429)]
    for _ in range(2):
        sched.run_once()
        clock.advance(25)
    sched.run_once()  # succeeds
    clock.advance(25)
    fetch.errors = [FetchError("blocked", "x", 429)]
    sched.run_once()
    assert sched.paused_until(clock.t) == 0


def test_an_unexpected_bug_does_not_kill_the_scheduler(service, user, sched, clock, fetch):
    search(service, user)
    fetch.error = RuntimeError("boom")
    assert sched.run_once() is True
    f = feed(service)[0]
    assert f["last_status"] == "bad_response" and "RuntimeError" in f["last_error"]


def test_every_request_is_logged_and_counted(service, user, sched, clock, fetch):
    search(service, user, "a")
    search(service, user, "b")
    sched.run_once()
    clock.advance(25)
    fetch.error = FetchError("blocked", "HTTP 429", 429)
    sched.run_once()
    status = service.status(clock.t)
    assert status["requests_last_hour"] == 2
    assert status["last_request"]["outcome"] == "blocked"
    assert status["last_request"]["http_status"] == 429
    assert status["feeds"]["backing_off"] == 1
