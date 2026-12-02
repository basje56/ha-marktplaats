from types import SimpleNamespace

from conftest import make_listing
from mp.models import Listing, details_from

CAR = [
    {"key": "constructionYear", "value": "2021"},
    {"key": "mileage", "value": "112812", "unit": "km"},
    {"key": "fuel", "value": "Elektrisch"},
    {"key": "transmission", "value": "Automaat"},
    {"key": "body", "value": "SUV of Terreinwagen"},
    {"key": "options", "value": "Lane Keeping Assist"},
]


# ---------------------------------------------------------------------- details

def test_car_details_in_a_fixed_order():
    assert details_from(CAR) == "2021 · 112.812 km · Elektrisch · Automaat"


def test_other_things_show_their_condition():
    assert details_from([{"key": "condition", "value": "Gebruikt"}, {"key": "delivery", "value": "Ophalen"}]) == "Gebruikt"


def test_no_or_odd_attributes_give_nothing():
    assert details_from(None) is None
    assert details_from([]) is None
    assert details_from(["x", {"key": 1}, {"key": "fuel", "value": ""}]) is None


def test_details_come_from_the_library_listing():
    raw = SimpleNamespace(
        id="m1", title="Skoda", link="https://link.marktplaats.nl/m1", price=28944.0,
        first_image=None, description="", location=None, date=None, attributes=CAR,
        price_as_string=lambda lang: "€ 28.944,00", price_type=None,
    )
    assert Listing.from_library(raw).details == "2021 · 112.812 km · Elektrisch · Automaat"


# ------------------------------------------------------------------- the service

def setup(service, user):
    search = service.create_search(user["id"], {"query": "enyaq", "kind": "follow", "all_nl": True})
    with service.db.tx() as conn:
        feed_id = conn.execute("SELECT feed_id FROM searches WHERE id = ?", (search["id"],)).fetchone()[0]
    return search, feed_id


def result(service, user, search):
    [r] = service.list_results(user["id"], search["id"])
    return r


def test_details_are_stored_and_kept(service, user):
    search, feed = setup(service, user)
    service.ingest(feed, [make_listing("m1", details="2021 · 112.812 km")], "full")
    assert result(service, user, search)["details"] == "2021 · 112.812 km"
    # A later fetch without attributes does not wipe them.
    service.ingest(feed, [make_listing("m1")], "window")
    assert result(service, user, search)["details"] == "2021 · 112.812 km"


def test_a_lower_price_is_a_drop(service, user, clock):
    search, feed = setup(service, user)
    service.ingest(feed, [make_listing("m1", price=31950.0)], "full")
    r = result(service, user, search)
    assert r["price_before"] is None and r["price_dropped_at"] is None

    clock.advance(3600)
    service.ingest(feed, [make_listing("m1", price=29950.0)], "window")
    r = result(service, user, search)
    assert (r["price"], r["price_before"]) == (29950.0, 31950.0)
    assert r["price_dropped_at"] is not None


def test_two_drops_show_the_whole_reduction(service, user):
    search, feed = setup(service, user)
    for price in (31950.0, 29950.0, 28500.0):
        service.ingest(feed, [make_listing("m1", price=price)], "window" if price != 31950.0 else "full")
    r = result(service, user, search)
    assert (r["price"], r["price_before"]) == (28500.0, 31950.0)


def test_the_same_price_keeps_the_drop(service, user):
    search, feed = setup(service, user)
    for price in (31950.0, 29950.0, 29950.0):
        service.ingest(feed, [make_listing("m1", price=price)], "window" if price != 31950.0 else "full")
    assert result(service, user, search)["price_before"] == 31950.0


def test_back_at_the_old_price_is_no_drop(service, user):
    search, feed = setup(service, user)
    for price in (31950.0, 29950.0, 31950.0):
        service.ingest(feed, [make_listing("m1", price=price)], "window" if price != 31950.0 else "full")
    r = result(service, user, search)
    assert r["price_before"] is None and r["price_dropped_at"] is None


def test_a_higher_price_is_no_drop(service, user):
    search, feed = setup(service, user)
    service.ingest(feed, [make_listing("m1", price=100.0)], "full")
    service.ingest(feed, [make_listing("m1", price=120.0)], "window")
    assert result(service, user, search)["price_before"] is None


def test_bieden_is_no_drop(service, user):
    search, feed = setup(service, user)
    service.ingest(feed, [make_listing("m1", price=100.0)], "full")
    service.ingest(feed, [make_listing("m1", price=0.0, price_text="Bieden", price_known=False)], "window")
    assert result(service, user, search)["price_before"] is None


def test_favourites_show_the_drop(service, user):
    search, feed = setup(service, user)
    service.ingest(feed, [make_listing("m1", price=100.0)], "full")
    r = result(service, user, search)
    service.set_favourite(user["id"], r["id"], True)
    service.ingest(feed, [make_listing("m1", price=80.0)], "window")
    [fav] = service.list_favourites(user["id"])
    assert (fav["price"], fav["price_before"]) == (80.0, 100.0)


def test_the_wastebin_forgets_details_and_drops(service, user):
    search, feed = setup(service, user)
    service.ingest(feed, [make_listing("m1", price=100.0, details="2021")], "full")
    service.ingest(feed, [make_listing("m1", price=80.0)], "window")
    service.hide_result(user["id"], result(service, user, search)["id"])
    with service.db.tx() as conn:
        row = conn.execute("SELECT details, price_before, price_dropped_at FROM results").fetchone()
    assert tuple(row) == (None, None, None)
