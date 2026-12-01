from datetime import date, datetime, timezone
from types import SimpleNamespace

import marktplaats
import pytest
import requests

from mp.fetcher import (
    FetchError, build_query, classify_error, clean_exclude_terms, fetch_feed,
)
from mp.models import FeedSpec


# ---------------------------------------------------------------- query building

def test_build_query_without_exclusions():
    assert build_query("  racefiets   56cm ", []) == "racefiets 56cm"


def test_build_query_excludes_words_and_phrases():
    assert build_query("fiets", ["elektrisch", "dames fiets"]) == 'fiets -elektrisch -"dames fiets"'


def test_exclude_terms_are_cleaned():
    assert clean_exclude_terms(['  "Elektrisch" ', "-kapot", "elektrisch", "", "  ", "+x"]) == [
        "Elektrisch", "kapot", "x",
    ]


def test_exclude_terms_are_limited():
    assert len(clean_exclude_terms([f"w{i}" for i in range(50)])) == 20
    assert len(clean_exclude_terms(["x" * 200])[0]) == 40


# ------------------------------------------------------------ error classification

def _response(status):
    return SimpleNamespace(status_code=status)


@pytest.mark.parametrize(
    ("error", "category", "status"),
    [
        (requests.HTTPError(response=_response(429)), "blocked", 429),
        (requests.HTTPError(response=_response(403)), "blocked", 403),
        (requests.HTTPError(response=_response(503)), "server", 503),
        (requests.HTTPError(response=_response(404)), "bad_response", 404),
        (marktplaats.BadStatusCodeError("bad", _response(429)), "blocked", 429),
        (marktplaats.JSONDecodeError("not json", "<html>"), "bad_response", None),
        (requests.ConnectionError("down"), "network", None),
        (requests.Timeout(), "network", None),
        (KeyError("listings"), "bad_response", None),
        (ValueError("x"), "bad_response", None),
    ],
)
def test_classify_error(error, category, status):
    result = classify_error(error)
    assert isinstance(result, FetchError)
    assert result.category == category
    assert result.http_status == status


def test_a_real_bug_is_not_hidden():
    with pytest.raises(RuntimeError):
        classify_error(RuntimeError("bug"))


# ------------------------------------------------------------------- fetching

def raw(listing_id):
    item = SimpleNamespace(
        id=listing_id, title=f"t{listing_id}", link=f"https://link/{listing_id}", price=5.0,
        description="d", location=SimpleNamespace(city="Utrecht"), date=date(2026, 1, 5),
        first_image=None,
    )
    item.price_as_string = lambda lang="en": "€ 5.00"
    return item


class FakeQuery:
    """Stands in for marktplaats.SearchQuery: serves ``pages`` and records kwargs."""

    calls: list[dict] = []
    pages: list[int] = []  # number of listings per page
    totals: list = [12345]  # total_result_count per request (None = not provided)
    error: Exception | None = None

    def __init__(self, **kwargs):
        if FakeQuery.error:
            raise FakeQuery.error
        self.index = len(FakeQuery.calls)
        FakeQuery.calls.append(kwargs)
        self.total_result_count = FakeQuery.totals[min(self.index, len(FakeQuery.totals) - 1)]

    def get_listings(self):
        size = FakeQuery.pages[min(self.index, len(FakeQuery.pages) - 1)]
        base = self.index * 1000
        return [raw(f"m{base + n}") for n in range(size)]


@pytest.fixture(autouse=True)
def fake_query(monkeypatch):
    FakeQuery.calls = []
    FakeQuery.pages = [3]
    FakeQuery.totals = [12345]
    FakeQuery.error = None
    monkeypatch.setattr(marktplaats, "SearchQuery", FakeQuery)


def spec(**kw):
    return FeedSpec(query="fiets -elektrisch", **kw)


def test_request_parameters():
    fetch_feed(spec(zip_code="1012AB", distance_km=25, price_min=10, price_max=200))
    [call] = FakeQuery.calls
    assert call["query"] == "fiets -elektrisch"
    assert call["zip_code"] == "1012AB"
    assert call["distance_km"] == 25
    assert (call["price_from"], call["price_to"]) == (10, 200)
    assert call["limit"] == 100 and call["offset"] == 0
    assert call["sort_by"] == marktplaats.SortBy.DATE
    assert call["offered_since"] is None
    assert "category" not in call


def test_heel_nederland_sends_no_distance():
    fetch_feed(spec())
    [call] = FakeQuery.calls
    assert call["distance_km"] is None
    assert call["zip_code"] == ""
    assert call["price_from"] is None and call["price_to"] is None


def test_maps_listings():
    result = fetch_feed(spec())
    assert [item.id for item in result.listings] == ["m0", "m1", "m2"]
    assert result.requests == 1 and not result.truncated
    assert result.listings[0].city == "Utrecht"
    assert result.listings[0].price_text == "€ 5.00"


def test_full_fetch_is_always_one_request_even_with_a_full_page():
    FakeQuery.pages = [100]
    result = fetch_feed(spec(), page_size=100)
    assert result.requests == 1 and len(result.listings) == 100
    assert not result.truncated  # a full fetch makes no claim about completeness


def test_window_passes_a_timezone_aware_since():
    fetch_feed(spec(), since=datetime(2026, 1, 5, 11, 0))
    assert FakeQuery.calls[0]["offered_since"].tzinfo is timezone.utc


def test_window_follows_full_pages_and_pauses_between_them():
    FakeQuery.pages = [100, 100, 40]
    sleeps = []
    result = fetch_feed(
        spec(), since=datetime(2026, 1, 5, tzinfo=timezone.utc), page_size=100,
        max_pages=3, page_gap_seconds=(4, 8), sleep=sleeps.append,
    )
    assert result.requests == 3 and len(result.listings) == 240 and not result.truncated
    assert [call["offset"] for call in FakeQuery.calls] == [0, 100, 200]
    assert len(sleeps) == 2 and all(4 <= pause <= 8 for pause in sleeps)


def test_window_marks_truncation_when_still_full_after_max_pages():
    FakeQuery.pages = [100]
    result = fetch_feed(
        spec(), since=datetime(2026, 1, 5, tzinfo=timezone.utc), page_size=100,
        max_pages=2, sleep=lambda _s: None,
    )
    assert result.requests == 2 and result.truncated


def test_the_total_comes_from_the_first_page():
    FakeQuery.pages = [100, 100, 40]
    FakeQuery.totals = [240, 99, 99]
    result = fetch_feed(
        spec(), since=datetime(2026, 1, 5, tzinfo=timezone.utc), max_pages=3, sleep=lambda _s: None,
    )
    assert result.total == 240


def test_a_missing_total_is_none():
    FakeQuery.totals = [None]
    assert fetch_feed(spec()).total is None


def test_errors_are_classified():
    FakeQuery.error = requests.ConnectionError("down")
    with pytest.raises(FetchError) as info:
        fetch_feed(spec())
    assert info.value.category == "network"
