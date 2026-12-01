import pytest

from conftest import make_listing
from mp.service import NotFound, QuotaExceeded, ValidationError

DAY = 86400


def follow(service, user, query="fiets", **kw):
    return service.create_search(user["id"], {"query": query, "kind": "follow", "all_nl": True, **kw})


def focus(service, user, query="fiets", **kw):
    return service.create_search(user["id"], {"query": query, "kind": "focus", "all_nl": True, **kw})


def feed_row(service, search):
    with service.db.tx() as conn:
        return dict(conn.execute(
            "SELECT f.* FROM feeds f JOIN searches s ON s.feed_id = f.id WHERE s.id = ?", (search["id"],)
        ).fetchone())


def count_feeds(service):
    with service.db.tx() as conn:
        return conn.execute("SELECT COUNT(*) FROM feeds").fetchone()[0]


def baseline(service, search, listings):
    """Do the first (full) fetch of a search."""
    feed_id = feed_row(service, search)["id"]
    service.ingest(feed_id, listings, "full")
    return feed_id


# ------------------------------------------------------------------------ users

def test_first_user_is_admin_and_names_are_unique(service):
    first = service.create_user("Piet", "1012 ab")
    second = service.create_user("Anna")
    assert first["is_admin"] and not second["is_admin"]
    assert first["home_zip"] == "1012AB"
    with pytest.raises(ValidationError):
        service.create_user("piet")


@pytest.mark.parametrize("bad", ["abc", "0123AB", "12345", "1012A"])
def test_home_zip_is_validated(service, bad):
    with pytest.raises(ValidationError):
        service.create_user("X", bad)


# -------------------------------------------------------------------- searches

def test_create_search_defaults(service, user):
    search = follow(service, user)
    assert search["interval_minutes"] == 30 and search["all_nl"] and search["active"]
    assert search["unseen"] == 0 and search["exclude"] == []
    assert focus(service, user, "iphone")["interval_minutes"] == 10


@pytest.mark.parametrize(
    ("data", "field"),
    [
        ({"query": "  "}, "query"),
        ({"query": "-elektrisch"}, "query"),
        ({"price_min": 100, "price_max": 50}, "price_min"),
        ({"price_min": "abc"}, "price_min"),
        ({"price_min": -5}, "price_min"),
        ({"all_nl": False, "distance_km": None}, "distance_km"),
        ({"all_nl": False, "distance_km": 0}, "distance_km"),
        ({"all_nl": False, "distance_km": 301}, "distance_km"),
        ({"kind": "other"}, "kind"),
        ({"kind": "follow", "interval_minutes": 10}, "interval_minutes"),
        ({"kind": "focus", "interval_minutes": 3}, "interval_minutes"),
        ({"kind": "focus", "interval_minutes": 61}, "interval_minutes"),
    ],
)
def test_validation(service, user, data, field):
    with pytest.raises(ValidationError) as info:
        service.create_search(user["id"], {"query": "fiets", "all_nl": True, **data})
    assert info.value.field == field


def test_distance_needs_the_home_postcode(service):
    bert = service.create_user("Bert")  # no postcode
    with pytest.raises(ValidationError) as info:
        service.create_search(bert["id"], {"query": "fiets", "all_nl": False, "distance_km": 25})
    assert info.value.field == "distance_km"


def test_distance_and_prices_are_stored_and_used_in_the_feed(service, user):
    search = service.create_search(user["id"], {
        "query": "fiets", "exclude": "elektrisch, kapot", "all_nl": False, "distance_km": "25",
        "price_min": "50", "price_max": "", "kind": "follow",
    })
    assert search["distance_km"] == 25 and not search["all_nl"]
    assert (search["price_min"], search["price_max"]) == (50, None)
    assert search["exclude"] == ["elektrisch", "kapot"]
    feed = feed_row(service, search)
    assert feed["query"] == "fiets -elektrisch -kapot"
    assert feed["zip_code"] == "1012AB" and feed["distance_km"] == 25 and feed["price_min"] == 50


def test_heel_nederland_overrides_a_distance_value(service, user):
    search = service.create_search(user["id"], {
        "query": "fiets", "all_nl": True, "distance_km": 25, "kind": "follow",
    })
    assert search["distance_km"] is None
    assert feed_row(service, search)["zip_code"] is None


def test_focus_quota_is_household_wide_and_ignores_paused_focus_searches(service, user):
    anna = service.create_user("Anna")
    searches = [focus(service, user, f"zoek{n}") for n in range(3)]
    searches += [focus(service, anna, f"zoekanna{n}") for n in range(2)]
    with pytest.raises(QuotaExceeded):
        focus(service, anna, "te veel")
    follow(service, anna, "volgen mag altijd")

    service.update_search(user["id"], searches[0]["id"], {"active": False})
    focus(service, anna, "nu wel")  # a slot is free again
    with pytest.raises(QuotaExceeded):
        service.update_search(user["id"], searches[0]["id"], {"active": True})


def test_switching_to_focus_respects_the_quota_and_fixes_the_interval(service, user):
    for n in range(5):
        focus(service, user, f"zoek{n}")
    slow = follow(service, user, "traag", interval_minutes=120)
    with pytest.raises(QuotaExceeded):
        service.update_search(user["id"], slow["id"], {"kind": "focus"})

    other = follow(service, user, "ander", interval_minutes=120)
    service.update_search(user["id"], searches_first(service, user)["id"], {"active": False})
    switched = service.update_search(user["id"], other["id"], {"kind": "focus"})
    assert switched["kind"] == "focus" and switched["interval_minutes"] == 10


def searches_first(service, user):
    return next(s for s in service.list_searches(user["id"]) if s["kind"] == "focus")


# ----------------------------------------------------------------------- feeds

def test_identical_searches_share_a_feed_and_orphans_are_removed(service, user):
    anna = service.create_user("Anna", "3511AB")
    a = follow(service, user, "Fiets")
    b = follow(service, anna, "fiets")
    assert feed_row(service, a)["id"] == feed_row(service, b)["id"]
    assert count_feeds(service) == 1

    c = follow(service, user, "fiets", price_max=100)
    assert count_feeds(service) == 2

    service.delete_search(user["id"], c["id"])
    assert count_feeds(service) == 1
    service.delete_search(user["id"], a["id"])
    assert count_feeds(service) == 1  # Anna still uses it
    service.delete_search(anna["id"], b["id"])
    assert count_feeds(service) == 0


def test_searches_with_a_distance_only_share_a_feed_for_the_same_postcode(service, user):
    anna = service.create_user("Anna", "3511AB")
    a = service.create_search(user["id"], {"query": "fiets", "all_nl": False, "distance_km": 25})
    b = service.create_search(anna["id"], {"query": "fiets", "all_nl": False, "distance_km": 25})
    assert feed_row(service, a)["id"] != feed_row(service, b)["id"]


def test_changing_the_home_postcode_moves_distance_searches_to_a_new_feed(service, user):
    search = service.create_search(user["id"], {"query": "fiets", "all_nl": False, "distance_km": 25})
    baseline(service, search, [make_listing("m1")])
    service.update_user(user["id"], {"home_zip": "3511AB"})
    assert feed_row(service, search)["zip_code"] == "3511AB"
    assert service.get_search(user["id"], search["id"])["visible"] == 0


def test_cannot_remove_the_postcode_while_searches_use_a_distance(service, user):
    service.create_search(user["id"], {"query": "fiets", "all_nl": False, "distance_km": 25})
    with pytest.raises(ValidationError):
        service.update_user(user["id"], {"home_zip": ""})


# --------------------------------------------------------------- results: basics

def test_the_first_fetch_is_a_baseline_and_not_announced(service, user):
    search = follow(service, user)
    baseline(service, search, [make_listing("m1"), make_listing("m2")])
    state = service.get_search(user["id"], search["id"])
    assert state["visible"] == 2 and state["unseen"] == 0


def test_new_listings_are_unseen_and_not_duplicated(service, user):
    search = follow(service, user)
    feed_id = baseline(service, search, [make_listing("m1")])
    assert service.ingest(feed_id, [make_listing("m2"), make_listing("m1")], "full") == 1
    assert service.ingest(feed_id, [make_listing("m2"), make_listing("m1")], "full") == 0
    state = service.get_search(user["id"], search["id"])
    assert state["visible"] == 2 and state["unseen"] == 1
    results = service.list_results(user["id"], search["id"])
    assert results[0]["listing_id"] == "m2" and results[0]["is_new"]  # new ones first
    assert not results[1]["is_new"]


def test_a_window_fetch_waits_for_the_baseline(service, user):
    search = follow(service, user)
    feed_id = feed_row(service, search)["id"]
    service.ingest(feed_id, [make_listing("m1")], "window")
    assert service.get_search(user["id"], search["id"])["visible"] == 0
    service.ingest(feed_id, [make_listing("m1")], "full")
    assert service.get_search(user["id"], search["id"])["visible"] == 1


def test_changed_price_is_updated(service, user):
    search = follow(service, user)
    feed_id = baseline(service, search, [make_listing("m1", price_text="€ 10.00")])
    service.ingest(feed_id, [make_listing("m1", price_text="€ 8.00")], "full")
    assert service.list_results(user["id"], search["id"])[0]["price_text"] == "€ 8.00"


def test_mark_seen_resets_the_counter(service, user):
    search = follow(service, user)
    feed_id = baseline(service, search, [make_listing("m1")])
    service.ingest(feed_id, [make_listing("m2"), make_listing("m3")], "full")
    assert service.summary(user["id"])["unseen_total"] == 2
    assert service.mark_seen(user["id"], search["id"]) == 2
    assert service.summary(user["id"])["unseen_total"] == 0


def test_inactive_searches_do_not_collect_results(service, user):
    search = follow(service, user)
    feed_id = baseline(service, search, [make_listing("m1")])
    service.update_search(user["id"], search["id"], {"active": False})
    service.ingest(feed_id, [make_listing("m2")], "full")
    assert service.get_search(user["id"], search["id"])["visible"] == 1


def test_resuming_starts_with_a_clean_slate(service, user):
    search = follow(service, user)
    feed_id = baseline(service, search, [make_listing("m1")])
    service.update_search(user["id"], search["id"], {"active": False})
    service.update_search(user["id"], search["id"], {"active": True})
    service.ingest(feed_id, [make_listing("m1"), make_listing("m2")], "full")
    assert service.get_search(user["id"], search["id"])["unseen"] == 0


# ------------------------------------------------------ favourite, trash, expiry

def test_favourites(service, user):
    search = follow(service, user)
    feed_id = baseline(service, search, [make_listing("m1")])
    service.ingest(feed_id, [make_listing("m2"), make_listing("m1")], "full")
    new = service.list_results(user["id"], search["id"])[0]
    fav = service.set_favourite(user["id"], new["id"], True)
    assert fav["favourite"] and not fav["is_new"]  # favouriting implies seen
    assert [r["listing_id"] for r in service.list_favourites(user["id"])] == ["m2"]
    assert [r["listing_id"] for r in service.list_results(user["id"], search["id"], "favourites")] == ["m2"]
    service.set_favourite(user["id"], new["id"], False)
    assert service.list_favourites(user["id"]) == []


def test_trash_is_forever_and_the_listing_is_not_announced_again(service, user):
    search = follow(service, user)
    feed_id = baseline(service, search, [make_listing("m1")])
    result = service.list_results(user["id"], search["id"])[0]
    service.set_favourite(user["id"], result["id"], True)
    service.hide_result(user["id"], result["id"])

    assert service.list_results(user["id"], search["id"]) == []
    assert service.list_favourites(user["id"]) == []
    assert service.ingest(feed_id, [make_listing("m1")], "full") == 0
    assert service.get_search(user["id"], search["id"])["visible"] == 0
    with pytest.raises(NotFound):
        service.set_favourite(user["id"], result["id"], True)


def test_seen_results_expire_but_favourites_and_unseen_stay(service, user, clock):
    search = follow(service, user)
    feed_id = baseline(service, search, [make_listing("old"), make_listing("fav")])
    fav = next(r for r in service.list_results(user["id"], search["id"]) if r["listing_id"] == "fav")
    service.set_favourite(user["id"], fav["id"], True)
    service.ingest(feed_id, [make_listing("unseen")], "full")

    clock.advance(23 * 3600)
    assert service.housekeeping()["expired"] == 0  # not yet 24 hours

    clock.advance(2 * 3600)
    assert service.housekeeping()["expired"] == 1
    ids = {r["listing_id"] for r in service.list_results(user["id"], search["id"])}
    assert ids == {"fav", "unseen"}


def test_expired_listings_do_not_come_back_as_new(service, user, clock):
    search = follow(service, user)
    feed_id = baseline(service, search, [make_listing("m1")])
    clock.advance(8 * DAY)
    service.housekeeping()
    assert service.ingest(feed_id, [make_listing("m1")], "full") == 0
    assert service.get_search(user["id"], search["id"])["visible"] == 0


def test_tombstones_are_purged_much_later(service, user, clock):
    search = follow(service, user)
    baseline(service, search, [make_listing("m1")])
    clock.advance(8 * DAY)
    service.housekeeping()
    clock.advance(70 * DAY)
    assert service.housekeeping()["purged"] == 1


# ------------------------------------------------------------ editing a search

def test_changing_what_is_searched_resets_but_keeps_favourites_and_trash(service, user):
    search = follow(service, user)
    feed_id = baseline(service, search, [make_listing("keep"), make_listing("drop"), make_listing("trash")])
    results = {r["listing_id"]: r for r in service.list_results(user["id"], search["id"])}
    service.set_favourite(user["id"], results["keep"]["id"], True)
    service.hide_result(user["id"], results["trash"]["id"])

    updated = service.update_search(user["id"], search["id"], {"price_max": 50})
    assert updated["visible"] == 1  # only the favourite
    new_feed = feed_row(service, search)
    assert new_feed["id"] != feed_id and new_feed["price_max"] == 50 and new_feed["force_full"] == 1

    service.ingest(new_feed["id"], [make_listing("trash"), make_listing("drop"), make_listing("keep")], "full")
    after = {r["listing_id"] for r in service.list_results(user["id"], search["id"])}
    assert after == {"keep", "drop"}  # trash stays gone, baseline is not "new"
    assert service.get_search(user["id"], search["id"])["unseen"] == 0


def test_changing_only_the_interval_keeps_everything(service, user):
    search = follow(service, user)
    baseline(service, search, [make_listing("m1")])
    updated = service.update_search(user["id"], search["id"], {"interval_minutes": 90})
    assert updated["visible"] == 1 and updated["interval_minutes"] == 90


def test_setting_a_distance_on_an_existing_heel_nederland_search(service, user):
    search = follow(service, user)
    updated = service.update_search(user["id"], search["id"], {"all_nl": False, "distance_km": 50})
    assert updated["distance_km"] == 50
    updated = service.update_search(user["id"], search["id"], {"all_nl": True})
    assert updated["distance_km"] is None


# -------------------------------------------------------------------- ownership

def test_users_cannot_touch_each_others_data(service, user):
    anna = service.create_user("Anna")
    search = follow(service, user)
    feed_id = baseline(service, search, [make_listing("m1")])
    result = service.list_results(user["id"], search["id"])[0]

    for call in (
        lambda: service.get_search(anna["id"], search["id"]),
        lambda: service.update_search(anna["id"], search["id"], {"active": False}),
        lambda: service.delete_search(anna["id"], search["id"]),
        lambda: service.list_results(anna["id"], search["id"]),
        lambda: service.mark_seen(anna["id"], search["id"]),
        lambda: service.set_favourite(anna["id"], result["id"], True),
        lambda: service.hide_result(anna["id"], result["id"]),
        lambda: service.request_check(anna["id"], search["id"]),
    ):
        with pytest.raises(NotFound):
            call()
    assert service.list_searches(anna["id"]) == []
    assert feed_id


def test_two_users_with_the_same_search_have_their_own_state(service, user):
    anna = service.create_user("Anna")
    a = follow(service, user)
    b = follow(service, anna)
    feed_id = baseline(service, a, [make_listing("m1")])
    service.ingest(feed_id, [make_listing("m2"), make_listing("m1")], "full")
    service.mark_seen(user["id"], a["id"])
    assert service.get_search(user["id"], a["id"])["unseen"] == 0
    assert service.get_search(anna["id"], b["id"])["unseen"] == 1


# ------------------------------------------------------- total at marktplaats.nl

@pytest.mark.parametrize(("total", "broad"), [(0, False), (43, False), (80, False), (81, True), (100, True), (206000, True)])
def test_broad_means_too_many_for_a_complete_full_fetch(service, user, total, broad):
    search = follow(service, user)
    assert service.get_search(user["id"], search["id"])["total_results"] is None
    assert service.get_search(user["id"], search["id"])["broad"] is False
    service.record_success(feed_row(service, search)["id"], 1000.0, "full", 2000.0, 0, total)
    state = service.get_search(user["id"], search["id"])
    assert state["total_results"] == total and state["broad"] is broad


def test_a_window_never_overwrites_the_total(service, user):
    search = follow(service, user)
    feed_id = feed_row(service, search)["id"]
    service.record_success(feed_id, 1000.0, "full", 2000.0, 0, 5000)
    service.record_success(feed_id, 1100.0, "window", 2100.0, 0, 7)
    service.record_success(feed_id, 1200.0, "full", 2200.0, 0, None)  # unknown: keep what we had
    assert service.get_search(user["id"], search["id"])["total_results"] == 5000


# ------------------------------------------------------------------- sorting

def ids_of(service, user, search, sort="newest", view="visible"):
    return [r["listing_id"] for r in service.list_results(user["id"], search["id"], view, sort)]


def seeded(service, user, listings):
    search = follow(service, user)
    baseline(service, search, listings)
    return search


def test_newest_sorts_on_the_listing_number_not_as_text(service, user):
    search = seeded(service, user, [make_listing("m9"), make_listing("m100"), make_listing("m10"), make_listing("m2")])
    assert ids_of(service, user, search) == ["m100", "m10", "m9", "m2"]
    assert ids_of(service, user, search, "newest") == ids_of(service, user, search)  # the default


def test_newest_does_not_group_on_new_or_seen(service, user):
    search = seeded(service, user, [make_listing("m1"), make_listing("m3")])
    feed_id = feed_row(service, search)["id"]
    service.ingest(feed_id, [make_listing("m2")], "full")  # new, but older than m3
    assert ids_of(service, user, search) == ["m3", "m2", "m1"]


def test_price_sorting_puts_listings_without_a_real_price_last_in_both_directions(service, user):
    search = seeded(service, user, [
        make_listing("m1", price=50.0, price_text="€ 50.00"),
        make_listing("m2", price=10.0, price_text="€ 10.00"),
        make_listing("m3", price=30.0, price_text="€ 30.00"),
        make_listing("m4", price=0.0, price_text="Gratis"),
        make_listing("m5", price=0.0, price_text="Bieden", price_known=False),
        make_listing("m6", price=0.0, price_text="Zie omschrijving", price_known=False),
    ])
    assert ids_of(service, user, search, "price_asc") == ["m4", "m2", "m3", "m1", "m6", "m5"]
    assert ids_of(service, user, search, "price_desc") == ["m1", "m3", "m2", "m4", "m6", "m5"]


def test_equal_prices_come_newest_first(service, user):
    search = seeded(service, user, [make_listing(f"m{n}", price=20.0) for n in (3, 11, 7)])
    assert ids_of(service, user, search, "price_asc") == ["m11", "m7", "m3"]
    assert ids_of(service, user, search, "price_desc") == ["m11", "m7", "m3"]


def test_a_price_update_changes_the_sort_position(service, user):
    search = seeded(service, user, [make_listing("m1", price=50.0), make_listing("m2", price=30.0)])
    assert ids_of(service, user, search, "price_asc") == ["m2", "m1"]
    service.ingest(feed_row(service, search)["id"], [make_listing("m1", price=5.0, price_text="€ 5.00")], "full")
    assert ids_of(service, user, search, "price_asc") == ["m1", "m2"]


def test_a_listing_that_loses_its_price_goes_to_the_end(service, user):
    search = seeded(service, user, [make_listing("m1", price=50.0), make_listing("m2", price=30.0)])
    service.ingest(feed_row(service, search)["id"],
                   [make_listing("m2", price=0.0, price_text="Bieden", price_known=False)], "full")
    assert ids_of(service, user, search, "price_asc") == ["m1", "m2"]


def test_favourites_are_sorted_too(service, user):
    search = seeded(service, user, [make_listing("m1", price=50.0), make_listing("m2", price=10.0), make_listing("m3")])
    for result in service.list_results(user["id"], search["id"]):
        if result["listing_id"] != "m3":
            service.set_favourite(user["id"], result["id"], True)
    assert [r["listing_id"] for r in service.list_favourites(user["id"], "price_asc")] == ["m2", "m1"]
    assert [r["listing_id"] for r in service.list_favourites(user["id"], "price_desc")] == ["m1", "m2"]
    assert [r["listing_id"] for r in service.list_favourites(user["id"])] == ["m2", "m1"]  # newest
    assert ids_of(service, user, search, "price_asc", "favourites") == ["m2", "m1"]


def test_an_unknown_sort_is_refused(service, user):
    search = seeded(service, user, [make_listing("m1")])
    with pytest.raises(ValidationError) as info:
        service.list_results(user["id"], search["id"], "visible", "random")
    assert info.value.field == "sort"
    with pytest.raises(ValidationError):
        service.list_favourites(user["id"], "price_asc; DROP TABLE results")


def test_results_report_whether_the_price_is_real(service, user):
    search = seeded(service, user, [make_listing("m1"), make_listing("m2", price_text="Bieden", price_known=False)])
    flags = {r["listing_id"]: r["price_known"] for r in service.list_results(user["id"], search["id"])}
    assert flags == {"m1": True, "m2": False}
