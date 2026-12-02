import json
from types import SimpleNamespace

import marktplaats
import pytest

from mp import fetcher
from mp.fetcher import fetch_feed
from mp.models import FeedSpec
from mp.mplink import LinkError, parse_link, request_params, slug
from mp.service import ValidationError

ENYAQ = ("https://www.marktplaats.nl/l/auto-s/skoda/f/enyaq/13808/"
         "#q:iv+80+sportline+trekhaak|PriceCentsFrom:2500000|PriceCentsTo:3500000|mileageTo:125001|postcode:5388XG")


# --------------------------------------------------------------------- parsing

def test_slug_matches_the_website():
    assert slug("Auto's") == "auto-s"
    assert slug("Citroën") == "citroen"
    assert slug("Audio, tv en foto") == "audio-tv-en-foto"


def test_a_car_link_gives_category_model_mileage_text_and_price():
    parsed = parse_link(ENYAQ)
    assert parsed["query"] == "iv 80 sportline trekhaak"
    assert (parsed["price_min"], parsed["price_max"]) == (25000, 35000)
    filters = parsed["filters"]
    assert (filters["l1"], filters["l2"], filters["attr_ids"]) == (91, [151], [13808])
    assert filters["ranges"] == [["mileage", None, 125001]]
    assert filters["label"] == "Auto's › Skoda · enyaq · km-stand tot 125001"


def test_request_params_are_what_the_website_sends():
    assert request_params(parse_link(ENYAQ)["filters"]) == {
        "l1CategoryId": "91", "l2CategoryIds": "151",
        "attributesById[]": [13808], "attributeRanges[]": ["mileage:null:125001"],
    }


def test_several_filter_values_and_ranges():
    parsed = parse_link("https://www.marktplaats.nl/l/auto-s/volkswagen/f/benzine+automaat/473+535/"
                        "#constructionYearFrom:2018|constructionYearTo:2022|sortBy:PRICE")
    assert parsed["filters"]["attr_ids"] == [473, 535]
    assert parsed["filters"]["ranges"] == [["constructionYear", 2018, 2022]]
    assert "bouwjaar 2018–2022" in parsed["filters"]["label"]
    assert parsed["query"] is None


def test_a_plain_text_search_link():
    parsed = parse_link("https://www.marktplaats.nl/q/racefiets/#PriceCentsTo:50000")
    assert parsed["query"] == "racefiets"
    assert parsed["price_max"] == 500
    assert parsed["filters"]["l1"] is None


def test_a_saved_search_link_in_a_category():
    parsed = parse_link("https://www.marktplaats.nl/l/hobby-en-vrije-tijd/q/mercedes+sl+450/"
                        "#searchInTitleAndDescription:true|asSavedSearch:true")
    assert parsed["query"] == "mercedes sl 450"
    assert parsed["filters"]["l1"] == 1099
    assert parsed["filters"]["label"] == "Hobby en Vrije tijd"


def test_unknown_keys_are_shown_not_silently_used():
    parsed = parse_link("https://www.marktplaats.nl/l/auto-s/#q:golf|somethingNew:1")
    assert "genegeerd: somethingNew" in parsed["filters"]["label"]


@pytest.mark.parametrize("link", [
    "",
    "https://evil.example/l/auto-s/",
    "javascript:alert(1)",
    "https://www.marktplaats.nl/v/auto-s/skoda/m123-enyaq",   # an ad, not a search
    "https://www.marktplaats.nl/l/bestaat-niet/",
    "https://www.marktplaats.nl/l/auto-s/bestaat-niet/",
    "https://www.marktplaats.nl/l/auto-s/f/enyaq/abc/",
    "https://www.marktplaats.nl/l/auto-s/#mileageTo:veel",
    "https://www.marktplaats.nl/l/auto-s/#q:" + "x" * 3000,
])
def test_bad_links_are_refused(link):
    with pytest.raises(LinkError):
        parse_link(link)


# --------------------------------------------------------------------- service

def test_a_search_from_a_link(service, user):
    search = service.create_search(user["id"], {"link": ENYAQ, "kind": "follow", "all_nl": True})
    assert search["query"] == "iv 80 sportline trekhaak"
    assert (search["price_min"], search["price_max"]) == (25000, 35000)
    assert search["link"] == ENYAQ
    assert search["filters_label"].startswith("Auto's › Skoda")
    with service.db.tx() as conn:
        feed = conn.execute("SELECT f.filters FROM feeds f JOIN searches s ON s.feed_id = f.id").fetchone()
    assert json.loads(feed["filters"])["l2"] == [151]


def test_the_form_wins_over_the_link(service, user):
    search = service.create_search(user["id"], {"link": ENYAQ, "query": "enyaq", "price_max": 30000,
                                                "kind": "follow", "all_nl": True})
    assert (search["query"], search["price_min"], search["price_max"]) == ("enyaq", 25000, 30000)


def test_a_category_link_needs_no_search_text(service, user):
    search = service.create_search(user["id"], {"link": "https://www.marktplaats.nl/l/auto-s/skoda/",
                                                "kind": "follow", "all_nl": True})
    assert search["query"] == ""


def test_without_text_or_category_there_is_nothing_to_search(service, user):
    with pytest.raises(ValidationError):
        service.create_search(user["id"], {"link": "https://www.marktplaats.nl/q/#PriceCentsTo:100",
                                           "kind": "follow", "all_nl": True})


def test_a_bad_link_is_a_validation_error(service, user):
    with pytest.raises(ValidationError) as err:
        service.create_search(user["id"], {"query": "x", "link": "https://example.com", "kind": "follow", "all_nl": True})
    assert err.value.field == "link"


def test_filters_give_their_own_feed(service, user):
    plain = service.create_search(user["id"], {"query": "skoda", "kind": "follow", "all_nl": True})
    linked = service.create_search(user["id"], {"query": "skoda", "kind": "follow", "all_nl": True,
                                                "link": "https://www.marktplaats.nl/l/auto-s/skoda/"})
    other = service.create_search(user["id"], {"query": "skoda", "kind": "follow", "all_nl": True,
                                               "link": "https://www.marktplaats.nl/l/auto-s/skoda/?x=1"})
    with service.db.tx() as conn:
        feeds = dict(conn.execute("SELECT id, feed_id FROM searches").fetchall())
    assert feeds[plain["id"]] != feeds[linked["id"]]
    assert feeds[linked["id"]] == feeds[other["id"]]  # same filters: one request


def test_changing_or_removing_the_link_starts_over(service, user):
    search = service.create_search(user["id"], {"link": ENYAQ, "kind": "follow", "all_nl": True})
    updated = service.update_search(user["id"], search["id"], {"link": ""})
    assert updated["link"] is None and updated["filters_label"] is None
    assert updated["query"] == "iv 80 sportline trekhaak"  # kept from the link


# --------------------------------------------------------------------- fetcher

class FakeResponse:
    status_code = 200
    text = ""

    def raise_for_status(self):
        pass

    def json(self):
        return {"listings": [], "totalResultCount": 6}


def test_a_filtered_search_sends_the_filters(monkeypatch):
    sent = {}

    def fake_get(url, params=None):
        sent.update(url=url, params=params)
        return FakeResponse()

    monkeypatch.setattr("marktplaats.utils.get_request", fake_get)
    spec = FeedSpec(query="iv 80", price_min=25000, price_max=35000,
                    filters=json.dumps(parse_link(ENYAQ)["filters"]))
    result = fetch_feed(spec, page_size=100)
    params = sent["params"]
    assert sent["url"] == fetcher.SEARCH_URL
    assert params["query"] == "iv 80"
    assert params["l1CategoryId"] == "91" and params["l2CategoryIds"] == "151"
    assert params["attributesById[]"] == [13808]
    assert params["attributeRanges[]"] == ["PriceCents:2500000:3500000", "mileage:null:125001"]
    assert params["sortBy"] == marktplaats.SortBy.DATE.value
    assert result.total == 6 and result.listings == []


def test_a_search_without_filters_still_uses_the_library(monkeypatch):
    used = []
    monkeypatch.setattr(marktplaats, "SearchQuery", lambda **kw: used.append(kw) or SimpleNamespace(
        get_listings=lambda: [], total_result_count=0))
    fetch_feed(FeedSpec(query="fiets"))
    assert used and used[0]["query"] == "fiets"
