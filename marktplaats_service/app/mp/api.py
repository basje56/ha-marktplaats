"""HTTP API of the search service.

Only the Home Assistant integration talks to this API. It sends ``X-User-Id`` with the
profile of the Home Assistant user. There is no login here, so the port must not be reachable
from the network: the add-on does not publish it (only Home Assistant can reach it).
"""

from __future__ import annotations

from flask import Flask, jsonify, request

from .config import MAX_FOCUS, Settings
from .db import Database
from .scheduler import Scheduler
from .service import NotFound, Service, ServiceError, Unauthorized


def create_app(settings: Settings, service: Service, scheduler: Scheduler | None = None) -> Flask:
    app = Flask(__name__, static_folder=None)

    def body() -> dict:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}

    def current_user_id() -> int:
        raw = request.headers.get("X-User-Id") or request.args.get("user")
        try:
            user_id = int(raw)
            service.get_user(user_id)
        except (TypeError, ValueError, NotFound):
            raise Unauthorized("Kies eerst een profiel.") from None
        return user_id

    @app.errorhandler(ServiceError)
    def service_error(err: ServiceError):
        return jsonify({"error": err.message, "field": err.field}), err.status

    # ---------------------------------------------------------- users, config

    @app.get("/api/users")
    def users():
        return jsonify(service.list_users())

    @app.post("/api/users")
    def create_user():
        data = body()
        return jsonify(service.create_user(data.get("name"), data.get("home_zip"))), 201

    @app.patch("/api/users/<int:user_id>")
    def update_user(user_id: int):
        me = service.get_user(current_user_id())
        if me["id"] != user_id and not me["is_admin"]:
            raise ServiceError("Je kunt alleen je eigen profiel wijzigen.")
        return jsonify(service.update_user(user_id, body()))

    @app.get("/api/config")
    def config():
        return jsonify({
            "focus": {
                "min": settings.focus_min_interval, "max": settings.focus_max_interval,
                "default": settings.focus_default_interval,
            },
            "follow": {
                "min": settings.follow_min_interval, "max": settings.follow_max_interval,
                "default": settings.follow_default_interval,
            },
            "max_distance_km": settings.max_distance_km,
            "max_focus": MAX_FOCUS,
        })

    @app.get("/api/status")
    def status():
        current_user_id()
        data = service.status()
        data["scheduler"] = scheduler.describe() if scheduler else {"running": False}
        return jsonify(data)

    @app.get("/api/summary")
    def summary():
        return jsonify(service.summary(current_user_id()))

    # -------------------------------------------------------------- searches

    @app.get("/api/searches")
    def list_searches():
        return jsonify(service.list_searches(current_user_id()))

    @app.post("/api/searches")
    def create_search():
        return jsonify(service.create_search(current_user_id(), body())), 201

    @app.patch("/api/searches/<int:search_id>")
    def update_search(search_id: int):
        return jsonify(service.update_search(current_user_id(), search_id, body()))

    @app.delete("/api/searches/<int:search_id>")
    def delete_search(search_id: int):
        service.delete_search(current_user_id(), search_id)
        return "", 204

    @app.post("/api/searches/<int:search_id>/check")
    def check_search(search_id: int):
        service.request_check(current_user_id(), search_id)
        return jsonify({"status": "queued"})

    @app.post("/api/searches/<int:search_id>/seen")
    def seen(search_id: int):
        return jsonify({"marked": service.mark_seen(current_user_id(), search_id)})

    @app.get("/api/searches/<int:search_id>/results")
    def results(search_id: int):
        view = "favourites" if request.args.get("view") == "favourites" else "visible"
        sort = request.args.get("sort", "newest")
        return jsonify(service.list_results(current_user_id(), search_id, view, sort))

    # --------------------------------------------------------------- results

    @app.get("/api/favourites")
    def favourites():
        return jsonify(service.list_favourites(current_user_id(), request.args.get("sort", "newest")))

    @app.post("/api/results/<int:result_id>/favourite")
    def favourite(result_id: int):
        value = body().get("value", True)
        return jsonify(service.set_favourite(current_user_id(), result_id, bool(value)))

    @app.post("/api/results/<int:result_id>/hide")
    def hide(result_id: int):
        service.hide_result(current_user_id(), result_id)
        return "", 204

    return app


def build(settings: Settings | None = None, start_scheduler: bool = True):
    """Wire everything together. Returns (app, service, scheduler)."""
    settings = settings or Settings.from_env()
    service = Service(Database(settings.db_path), settings)
    scheduler = Scheduler(service, settings)
    app = create_app(settings, service, scheduler)
    if start_scheduler:
        scheduler.start()
    return app, service, scheduler
