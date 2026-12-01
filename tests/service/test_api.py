import pytest

from conftest import make_listing
from mp.api import create_app


@pytest.fixture
def client(service, settings):
    return create_app(settings, service).test_client()


def h(user):
    return {"X-User-Id": str(user["id"])}


def test_a_profile_is_required(client, user):
    assert client.get("/api/searches").status_code == 401
    assert client.get("/api/searches", headers={"X-User-Id": "999"}).status_code == 401
    assert client.get("/api/searches", headers={"X-User-Id": "abc"}).status_code == 401
    assert client.get("/api/searches", headers=h(user)).status_code == 200



def test_profiles(client):
    created = client.post("/api/users", json={"name": "Piet", "home_zip": "1012 ab"})
    assert created.status_code == 201 and created.json["home_zip"] == "1012AB"
    assert created.json["is_admin"]
    assert client.post("/api/users", json={"name": "Piet"}).status_code == 400
    assert [u["name"] for u in client.get("/api/users").json] == ["Piet"]


def test_a_profile_can_only_change_itself_unless_admin(client, service):
    admin = service.create_user("Admin")
    anna = service.create_user("Anna")
    bert = service.create_user("Bert")
    assert client.patch(f"/api/users/{bert['id']}", json={"home_zip": "3511AB"}, headers=h(anna)).status_code == 400
    assert client.patch(f"/api/users/{anna['id']}", json={"home_zip": "3511AB"}, headers=h(anna)).status_code == 200
    assert client.patch(f"/api/users/{bert['id']}", json={"home_zip": "3511AB"}, headers=h(admin)).status_code == 200


def test_search_lifecycle(client, user):
    created = client.post("/api/searches", headers=h(user), json={
        "query": "fiets", "exclude": ["elektrisch"], "all_nl": False, "distance_km": 30,
        "price_min": 20, "price_max": 150, "kind": "focus",
    })
    assert created.status_code == 201
    sid = created.json["id"]
    assert created.json["interval_minutes"] == 10 and created.json["exclude"] == ["elektrisch"]

    changed = client.patch(f"/api/searches/{sid}", headers=h(user), json={"interval_minutes": 15})
    assert changed.status_code == 200 and changed.json["interval_minutes"] == 15

    assert [s["id"] for s in client.get("/api/searches", headers=h(user)).json] == [sid]
    assert client.post(f"/api/searches/{sid}/check", headers=h(user)).status_code == 200
    assert client.delete(f"/api/searches/{sid}", headers=h(user)).status_code == 204
    assert client.get("/api/searches", headers=h(user)).json == []


def test_validation_errors_name_the_field(client, user):
    response = client.post("/api/searches", headers=h(user), json={"query": "", "all_nl": True})
    assert response.status_code == 400 and response.json["field"] == "query"
    response = client.post("/api/searches", headers=h(user), json={"query": "fiets", "all_nl": False})
    assert response.status_code == 400 and response.json["field"] == "distance_km"


def test_the_focus_quota_gives_409(client, user):
    for n in range(5):
        assert client.post("/api/searches", headers=h(user), json={
            "query": f"zoek{n}", "all_nl": True, "kind": "focus"}).status_code == 201
    response = client.post("/api/searches", headers=h(user), json={"query": "zes", "all_nl": True, "kind": "focus"})
    assert response.status_code == 409
    assert client.get("/api/status", headers=h(user)).json["focus"] == {"used": 5, "max": 5}


def test_results_lifecycle(client, service, user):
    sid = client.post("/api/searches", headers=h(user), json={"query": "fiets", "all_nl": True}).json["id"]
    with service.db.tx() as conn:
        feed_id = conn.execute("SELECT feed_id FROM searches WHERE id = ?", (sid,)).fetchone()[0]
    service.ingest(feed_id, [make_listing("m1")], "full")
    service.ingest(feed_id, [make_listing("m2"), make_listing("m1")], "full")

    assert client.get("/api/summary", headers=h(user)).json["unseen_total"] == 1
    results = client.get(f"/api/searches/{sid}/results", headers=h(user)).json
    assert [r["listing_id"] for r in results] == ["m2", "m1"] and results[0]["is_new"]

    assert client.post(f"/api/searches/{sid}/seen", headers=h(user)).json["marked"] == 1
    assert client.get("/api/summary", headers=h(user)).json["unseen_total"] == 0

    first = results[0]["id"]
    fav = client.post(f"/api/results/{first}/favourite", headers=h(user), json={"value": True})
    assert fav.status_code == 200 and fav.json["favourite"]
    assert [r["listing_id"] for r in client.get("/api/favourites", headers=h(user)).json] == ["m2"]
    assert len(client.get(f"/api/searches/{sid}/results?view=favourites", headers=h(user)).json) == 1

    assert client.post(f"/api/results/{results[1]['id']}/hide", headers=h(user)).status_code == 204
    assert len(client.get(f"/api/searches/{sid}/results", headers=h(user)).json) == 1


def test_other_profiles_get_404_not_a_peek(client, service, user):
    anna = service.create_user("Anna")
    sid = client.post("/api/searches", headers=h(user), json={"query": "fiets", "all_nl": True}).json["id"]
    with service.db.tx() as conn:
        feed_id = conn.execute("SELECT feed_id FROM searches WHERE id = ?", (sid,)).fetchone()[0]
    service.ingest(feed_id, [make_listing("m1")], "full")
    rid = client.get(f"/api/searches/{sid}/results", headers=h(user)).json[0]["id"]

    assert client.get(f"/api/searches/{sid}/results", headers=h(anna)).status_code == 404
    assert client.patch(f"/api/searches/{sid}", headers=h(anna), json={"active": False}).status_code == 404
    assert client.delete(f"/api/searches/{sid}", headers=h(anna)).status_code == 404
    assert client.post(f"/api/results/{rid}/favourite", headers=h(anna), json={}).status_code == 404
    assert client.post(f"/api/results/{rid}/hide", headers=h(anna)).status_code == 404
    assert client.get("/api/searches", headers=h(anna)).json == []


def test_config_and_status(client, user):
    config = client.get("/api/config").json
    assert config["focus"]["min"] == 5 and config["follow"]["min"] == 30 and config["max_distance_km"] == 300
    status = client.get("/api/status", headers=h(user)).json
    assert status["requests_last_hour"] == 0 and status["paused_until"] is None
    assert status["scheduler"]["running"] is False


def test_sorting_through_the_api(client, service, user):
    sid = client.post("/api/searches", headers=h(user), json={"query": "fiets", "all_nl": True}).json["id"]
    with service.db.tx() as conn:
        feed_id = conn.execute("SELECT feed_id FROM searches WHERE id = ?", (sid,)).fetchone()[0]
    service.ingest(feed_id, [make_listing("m1", price=30.0), make_listing("m2", price=10.0),
                             make_listing("m3", price=0.0, price_text="Bieden", price_known=False)], "full")

    def order(query):
        return [r["listing_id"] for r in client.get(f"/api/searches/{sid}/results{query}", headers=h(user)).json]

    assert order("") == ["m3", "m2", "m1"]
    assert order("?sort=newest") == ["m3", "m2", "m1"]
    assert order("?sort=price_asc") == ["m2", "m1", "m3"]
    assert order("?sort=price_desc") == ["m1", "m2", "m3"]
    bad = client.get(f"/api/searches/{sid}/results?sort=nonsense", headers=h(user))
    assert bad.status_code == 400 and bad.json["field"] == "sort"
    assert client.get("/api/favourites?sort=price_asc", headers=h(user)).status_code == 200
    assert client.get("/api/favourites?sort=nonsense", headers=h(user)).status_code == 400


def test_max_focus_is_fixed_and_not_a_setting(client, monkeypatch):
    from mp.config import MAX_FOCUS, Settings
    monkeypatch.setenv("MP_MAX_FOCUS", "50")
    assert not hasattr(Settings.from_env(), "max_focus")
    assert MAX_FOCUS == 5
    assert client.get("/api/config").get_json()["max_focus"] == 5
