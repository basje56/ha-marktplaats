"""Domain logic: users, searches, results. No HTTP and no network in here."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import re
import sqlite3
import time
from typing import Any, Callable

from .config import MAX_FOCUS, Settings
from .db import Database
from .fetcher import build_query, clean_exclude_terms
from .models import Listing
from .mplink import LinkError, parse_link

ZIP_RE = re.compile(r"^[1-9][0-9]{3}([A-Za-z]{2})?$")
KINDS = ("focus", "follow")
SEARCH_FIELDS = (
    "query", "exclude", "price_min", "price_max", "distance_km", "all_nl",
    "kind", "interval_minutes", "active", "link",
)
MAX_PRICE = 10_000_000


class ServiceError(Exception):
    status = 400

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.field = field


class ValidationError(ServiceError):
    status = 400


class Unauthorized(ServiceError):
    status = 401


class NotFound(ServiceError):
    status = 404


class QuotaExceeded(ServiceError):
    status = 409


SORTS = ("newest", "price_asc", "price_desc")

# Listing numbers ("m2464034368") grow with time, so the number is the best "newest first" we
# have: marktplaats' own order within one day is not chronological.
_NEWEST = "CAST(LTRIM(r.listing_id, 'abcdefghijklmnopqrstuvwxyz') AS INTEGER) DESC, r.first_seen_at DESC, r.id DESC"
_ORDER = {
    "newest": _NEWEST,
    # Listings without a real price ("Bieden", "Zie omschrijving", ...) always come last.
    "price_asc": f"r.price_known DESC, r.price ASC, {_NEWEST}",
    "price_desc": f"r.price_known DESC, r.price DESC, {_NEWEST}",
}


def _order_by(sort: str) -> str:
    try:
        return _ORDER[sort]
    except KeyError:
        raise ValidationError("Onbekende sortering.", "sort") from None


def iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def normalize_zip(value: Any) -> str | None:
    text = "".join(str(value or "").split()).upper()
    if not text:
        return None
    if not ZIP_RE.match(text):
        raise ValidationError("Vul een Nederlandse postcode in, zoals 1012AB.", "home_zip")
    return text


def _optional_int(value: Any, field: str, low: int, high: int) -> int | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        number = int(float(str(value).replace(",", ".")))
    except ValueError:
        raise ValidationError("Vul een getal in.", field) from None
    if number < low or number > high:
        raise ValidationError(f"Kies een waarde tussen {low} en {high}.", field)
    return number


class Service:
    def __init__(self, db: Database, settings: Settings, clock: Callable[[], float] = time.time) -> None:
        self.db = db
        self.settings = settings
        self.clock = clock

    # ------------------------------------------------------------------ users

    def list_users(self) -> list[dict]:
        with self.db.tx() as conn:
            rows = conn.execute("SELECT * FROM users ORDER BY name COLLATE NOCASE").fetchall()
        return [self._user_dict(row) for row in rows]

    def get_user(self, user_id: int) -> dict:
        with self.db.tx() as conn:
            return self._user_dict(self._user_row(conn, user_id))

    def create_user(self, name: str, home_zip: Any = None, is_admin: bool = False) -> dict:
        name = re.sub(r"\s+", " ", str(name or "")).strip()
        if not name or len(name) > 40:
            raise ValidationError("Vul een naam in (maximaal 40 tekens).", "name")
        zip_code = normalize_zip(home_zip)
        with self.db.tx() as conn:
            first = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
            try:
                cur = conn.execute(
                    "INSERT INTO users (name, home_zip, is_admin, created_at) VALUES (?, ?, ?, ?)",
                    (name, zip_code, int(is_admin or first), self.clock()),
                )
            except sqlite3.IntegrityError:
                raise ValidationError("Dit profiel bestaat al.", "name") from None
            return self._user_dict(self._user_row(conn, cur.lastrowid))

    def update_user(self, user_id: int, data: dict) -> dict:
        with self.db.tx() as conn:
            row = self._user_row(conn, user_id)
            name = row["name"]
            if "name" in data:
                name = re.sub(r"\s+", " ", str(data["name"] or "")).strip()
                if not name or len(name) > 40:
                    raise ValidationError("Vul een naam in (maximaal 40 tekens).", "name")
            zip_code = row["home_zip"]
            zip_changed = False
            if "home_zip" in data:
                zip_code = normalize_zip(data["home_zip"])
                zip_changed = zip_code != row["home_zip"]
            try:
                conn.execute(
                    "UPDATE users SET name = ?, home_zip = ?, email = NULL WHERE id = ?",
                    (name, zip_code, user_id),
                )
            except sqlite3.IntegrityError:
                raise ValidationError("Dit profiel bestaat al.", "name") from None
            if zip_changed:
                # Searches with a distance now point at another place: start over.
                for search in conn.execute(
                    "SELECT id FROM searches WHERE user_id = ? AND distance_km IS NOT NULL", (user_id,)
                ).fetchall():
                    if zip_code is None:
                        raise ValidationError(
                            "Er zijn zoekopdrachten met een afstand; zet die eerst op Heel Nederland.",
                            "home_zip",
                        )
                    if self._attach_feed(conn, search["id"]):
                        self._reset_results(conn, search["id"])
            return self._user_dict(self._user_row(conn, user_id))

    @staticmethod
    def _user_dict(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "name": row["name"],
            "home_zip": row["home_zip"],
            "is_admin": bool(row["is_admin"]),
        }

    @staticmethod
    def _user_row(conn: sqlite3.Connection, user_id: int) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            raise NotFound("Profiel niet gevonden.")
        return row

    # --------------------------------------------------------------- searches

    def list_searches(self, user_id: int) -> list[dict]:
        with self.db.tx() as conn:
            self._user_row(conn, user_id)
            rows = conn.execute(
                "SELECT id FROM searches WHERE user_id = ? ORDER BY kind, query COLLATE NOCASE",
                (user_id,),
            ).fetchall()
            return [self._search_dict(conn, row["id"]) for row in rows]

    def get_search(self, user_id: int, search_id: int) -> dict:
        with self.db.tx() as conn:
            self._search_row(conn, user_id, search_id)
            return self._search_dict(conn, search_id)

    def create_search(self, user_id: int, data: dict) -> dict:
        with self.db.tx() as conn:
            user = self._user_row(conn, user_id)
            fields = self._clean_search(user, data, None)
            self._check_focus_quota(conn, fields, None)
            cur = conn.execute(
                """INSERT INTO searches (user_id, query, exclude, price_min, price_max,
                       distance_km, kind, interval_minutes, active, baseline_pending, created_at,
                       link, filters)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)""",
                (
                    user_id, fields["query"], json.dumps(fields["exclude"]), fields["price_min"],
                    fields["price_max"], fields["distance_km"], fields["kind"],
                    fields["interval_minutes"], int(fields["active"]), self.clock(),
                    fields["link"], fields["filters"],
                ),
            )
            search_id = cur.lastrowid
            self._attach_feed(conn, search_id)
            return self._search_dict(conn, search_id)

    def update_search(self, user_id: int, search_id: int, data: dict) -> dict:
        with self.db.tx() as conn:
            user = self._user_row(conn, user_id)
            row = self._search_row(conn, user_id, search_id)
            current = self._search_dict(conn, search_id)
            fields = self._clean_search(user, data, current)
            self._check_focus_quota(conn, fields, search_id)

            relevant = ("query", "exclude", "price_min", "price_max", "distance_km", "link")
            changed = any(current[key] != fields[key] for key in relevant)
            reactivated = fields["active"] and not row["active"]
            conn.execute(
                """UPDATE searches SET query = ?, exclude = ?, price_min = ?, price_max = ?,
                       distance_km = ?, kind = ?, interval_minutes = ?, active = ?, link = ?, filters = ?
                   WHERE id = ?""",
                (
                    fields["query"], json.dumps(fields["exclude"]), fields["price_min"],
                    fields["price_max"], fields["distance_km"], fields["kind"],
                    fields["interval_minutes"], int(fields["active"]),
                    fields["link"], fields["filters"], search_id,
                ),
            )
            if changed:
                self._reset_results(conn, search_id)
            elif reactivated:
                # Resuming starts with a clean slate instead of a flood of "new".
                conn.execute("UPDATE searches SET baseline_pending = 1 WHERE id = ?", (search_id,))
            self._attach_feed(conn, search_id, kick=changed or reactivated)
            return self._search_dict(conn, search_id)

    def delete_search(self, user_id: int, search_id: int) -> None:
        with self.db.tx() as conn:
            row = self._search_row(conn, user_id, search_id)
            conn.execute("DELETE FROM searches WHERE id = ?", (search_id,))
            self._drop_feed_if_unused(conn, row["feed_id"])

    def request_check(self, user_id: int, search_id: int) -> None:
        """'Nu zoeken': make the feed due. The scheduler still honours the budget,
        back-off and an emergency pause."""
        with self.db.tx() as conn:
            row = self._search_row(conn, user_id, search_id)
            if row["feed_id"] is not None:
                conn.execute(
                    "UPDATE feeds SET next_due_at = MIN(next_due_at, ?) WHERE id = ?",
                    (self.clock(), row["feed_id"]),
                )

    # -- validation -----------------------------------------------------------

    def _clean_search(self, user: sqlite3.Row, data: dict, current: dict | None) -> dict:
        s = self.settings
        merged: dict[str, Any] = dict(current or {})
        if current is not None and "all_nl" not in data:
            # Derived from distance_km; must not override a distance that is being set.
            merged.pop("all_nl", None)
        merged.update({key: data[key] for key in SEARCH_FIELDS if key in data})

        link = str(merged.get("link") or "").strip() or None
        filters = None
        if link:
            try:
                parsed = parse_link(link)
            except LinkError as err:
                raise ValidationError(str(err), "link") from None
            filters = parsed["filters"]
            # The form wins; what it leaves empty comes from the link.
            for key in ("query", "price_min", "price_max"):
                if merged.get(key) in (None, "") and parsed[key] is not None:
                    merged[key] = parsed[key]
            if not (filters["l1"] or filters["l2"] or filters["attr_ids"] or filters["ranges"]):
                filters = None  # only a text and/or price: the normal search does that

        query = re.sub(r"\s+", " ", str(merged.get("query") or "")).strip()
        if len(query) > 120 or (not query and not (filters and filters["l1"])):
            raise ValidationError(
                "Vul een zoekterm in (maximaal 120 tekens), of plak een link met een categorie.", "query"
            )
        if query.startswith("-"):
            raise ValidationError("Begin de zoekterm niet met een min; gebruik het veld Uitsluiten.", "query")

        exclude = merged.get("exclude") or []
        if isinstance(exclude, str):
            exclude = re.split(r"[,\n]", exclude)
        exclude = clean_exclude_terms(list(exclude))

        price_min = _optional_int(merged.get("price_min"), "price_min", 0, MAX_PRICE)
        price_max = _optional_int(merged.get("price_max"), "price_max", 0, MAX_PRICE)
        if price_min is not None and price_max is not None and price_min > price_max:
            raise ValidationError("De minimumprijs is hoger dan het maximum.", "price_min")

        all_nl = merged.get("all_nl")
        distance = merged.get("distance_km")
        if all_nl is True:
            distance_km = None
        else:
            distance_km = _optional_int(distance, "distance_km", 1, s.max_distance_km)
            if distance_km is None and all_nl is False:
                raise ValidationError("Vul een afstand in of kies Heel Nederland.", "distance_km")
        if distance_km is not None and not user["home_zip"]:
            raise ValidationError(
                "Stel eerst de postcode van huis in (profiel) om op afstand te zoeken.", "distance_km"
            )

        kind = merged.get("kind") or "follow"
        if kind not in KINDS:
            raise ValidationError("Kies Focus of Volgen.", "kind")
        low = s.focus_min_interval if kind == "focus" else s.follow_min_interval
        high = s.focus_max_interval if kind == "focus" else s.follow_max_interval
        default = s.focus_default_interval if kind == "focus" else s.follow_default_interval
        interval = merged.get("interval_minutes")
        if current is not None and "kind" in data and "interval_minutes" not in data:
            # Switching kind: the old interval may be outside the new range.
            if not low <= int(current["interval_minutes"]) <= high:
                interval = default
        interval = default if interval in (None, "") else _optional_int(interval, "interval_minutes", 0, 10**6)
        if interval is None or not low <= interval <= high:
            raise ValidationError(f"Het interval moet tussen {low} en {high} minuten liggen.", "interval_minutes")

        return {
            "query": query, "exclude": exclude, "price_min": price_min, "price_max": price_max,
            "distance_km": distance_km, "kind": kind, "interval_minutes": interval,
            "active": bool(merged.get("active", True)),
            "link": link, "filters": json.dumps(filters) if filters else None,
        }

    def _check_focus_quota(self, conn: sqlite3.Connection, fields: dict, exclude_id: int | None) -> None:
        if fields["kind"] != "focus" or not fields["active"]:
            return
        used = conn.execute(
            "SELECT COUNT(*) FROM searches WHERE kind = 'focus' AND active = 1 AND id IS NOT ?",
            (exclude_id,),
        ).fetchone()[0]
        if used >= MAX_FOCUS:
            raise QuotaExceeded(
                f"Er kunnen maximaal {MAX_FOCUS} focus-zoekopdrachten tegelijk actief zijn ({used} van {MAX_FOCUS}). "
                "Zet een andere focus-zoekopdracht op pauze of kies Volgen.",
                "kind",
            )

    # -- feeds ------------------------------------------------------------------

    def _attach_feed(self, conn: sqlite3.Connection, search_id: int, kick: bool = True) -> bool:
        """Point the search at the feed that matches its current settings.
        Returns True if the feed changed."""
        row = conn.execute(
            """SELECT s.*, u.home_zip FROM searches s JOIN users u ON u.id = s.user_id
               WHERE s.id = ?""",
            (search_id,),
        ).fetchone()
        query = build_query(row["query"], json.loads(row["exclude"]))
        zip_code = row["home_zip"] if row["distance_km"] is not None else None
        filters = row["filters"]
        parts = [query.casefold(), zip_code, row["distance_km"], row["price_min"], row["price_max"]]
        if filters:
            # Without a label: two links with the same filters share one feed (one request).
            spec = {k: v for k, v in json.loads(filters).items() if k != "label"}
            parts.append(json.dumps(spec, sort_keys=True))
        key = hashlib.sha1(json.dumps(parts).encode()).hexdigest()

        feed = conn.execute("SELECT id FROM feeds WHERE key = ?", (key,)).fetchone()
        now = self.clock()
        if feed is None:
            cur = conn.execute(
                """INSERT INTO feeds (key, query, zip_code, distance_km, price_min, price_max, next_due_at, filters)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (key, query, zip_code, row["distance_km"], row["price_min"], row["price_max"], now, filters),
            )
            feed_id = cur.lastrowid
        else:
            feed_id = feed["id"]

        changed = row["feed_id"] != feed_id
        if changed:
            conn.execute("UPDATE searches SET feed_id = ? WHERE id = ?", (feed_id, search_id))
            self._drop_feed_if_unused(conn, row["feed_id"])
        if (changed or kick) and row["active"]:
            # A search that needs its baseline wants a full fetch soon.
            conn.execute(
                "UPDATE feeds SET force_full = 1, next_due_at = MIN(next_due_at, ?) WHERE id = ?",
                (now, feed_id),
            )
        return changed

    @staticmethod
    def _drop_feed_if_unused(conn: sqlite3.Connection, feed_id: int | None) -> None:
        if feed_id is not None:
            conn.execute(
                "DELETE FROM feeds WHERE id = ? AND NOT EXISTS (SELECT 1 FROM searches WHERE feed_id = ?)",
                (feed_id, feed_id),
            )

    @staticmethod
    def _reset_results(conn: sqlite3.Connection, search_id: int) -> None:
        """The search changed: forget what it showed (keep favourites and trash)."""
        conn.execute(
            "DELETE FROM results WHERE search_id = ? AND favourite = 0 AND state != 'hidden'",
            (search_id,),
        )
        conn.execute("UPDATE searches SET baseline_pending = 1 WHERE id = ?", (search_id,))

    # -- row helpers ------------------------------------------------------------

    @staticmethod
    def _search_row(conn: sqlite3.Connection, user_id: int, search_id: int) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM searches WHERE id = ? AND user_id = ?", (search_id, user_id)
        ).fetchone()
        if row is None:
            raise NotFound("Zoekopdracht niet gevonden.")
        return row

    def _search_dict(self, conn: sqlite3.Connection, search_id: int) -> dict:
        row = conn.execute(
            """SELECT s.*, f.next_due_at, f.last_success_at, f.last_status, f.last_error, f.backoff_until,
                      f.total_results
               FROM searches s LEFT JOIN feeds f ON f.id = s.feed_id WHERE s.id = ?""",
            (search_id,),
        ).fetchone()
        counts = conn.execute(
            """SELECT
                 SUM(state = 'visible' AND seen_at IS NULL) AS unseen,
                 SUM(state = 'visible') AS visible,
                 SUM(state = 'visible' AND favourite = 1) AS favourites
               FROM results WHERE search_id = ?""",
            (search_id,),
        ).fetchone()
        return {
            "id": row["id"],
            "query": row["query"],
            "link": row["link"],
            "filters_label": json.loads(row["filters"])["label"] if row["filters"] else None,
            "exclude": json.loads(row["exclude"]),
            "price_min": row["price_min"],
            "price_max": row["price_max"],
            "distance_km": row["distance_km"],
            "all_nl": row["distance_km"] is None,
            "kind": row["kind"],
            "interval_minutes": row["interval_minutes"],
            "active": bool(row["active"]),
            "unseen": counts["unseen"] or 0,
            "visible": counts["visible"] or 0,
            "favourites": counts["favourites"] or 0,
            # Matches at marktplaats.nl (None until the first full fetch). "Broad" = too many for
            # one page (see full_fetch_max_total): then the list cannot show everything and new
            # ones come via the window, which can miss some. Narrow searches are complete.
            "total_results": row["total_results"],
            "broad": row["total_results"] is not None and row["total_results"] > self.settings.full_fetch_max_total,
            "next_check": iso(row["next_due_at"]) if row["active"] else None,
            "last_check": iso(row["last_success_at"]),
            "status": row["last_status"],
            "error": row["last_error"],
            "backoff_until": iso(row["backoff_until"]),
        }

    # ---------------------------------------------------------------- results

    def list_results(self, user_id: int, search_id: int, view: str = "visible", sort: str = "newest") -> list[dict]:
        order = _order_by(sort)
        with self.db.tx() as conn:
            self._search_row(conn, user_id, search_id)
            extra = " AND favourite = 1" if view == "favourites" else ""
            rows = conn.execute(
                f"""SELECT r.*, s.query AS search_query FROM results r
                    JOIN searches s ON s.id = r.search_id
                    WHERE r.search_id = ? AND r.state = 'visible'{extra}
                    ORDER BY {order}
                    LIMIT ?""",
                (search_id, self.settings.max_results_shown),
            ).fetchall()
        return [self._result_dict(row) for row in rows]

    def list_favourites(self, user_id: int, sort: str = "newest") -> list[dict]:
        order = _order_by(sort)
        with self.db.tx() as conn:
            self._user_row(conn, user_id)
            rows = conn.execute(
                f"""SELECT r.*, s.query AS search_query FROM results r
                    JOIN searches s ON s.id = r.search_id
                    WHERE s.user_id = ? AND r.state = 'visible' AND r.favourite = 1
                    ORDER BY {order}""",
                (user_id,),
            ).fetchall()
        return [self._result_dict(row) for row in rows]

    def latest_results(self, user_id: int, kind: str | None = None, limit: int = 15) -> list[dict]:
        """The most recently found visible results over all of a user's searches (for the
        a feed). Does not mark anything as seen."""
        if kind is not None and kind not in KINDS:
            raise ValidationError("Kies focus of follow.", "kind")
        limit = max(1, min(int(limit), 100))
        with self.db.tx() as conn:
            self._user_row(conn, user_id)
            rows = conn.execute(
                """SELECT r.*, s.query AS search_query, s.kind AS search_kind FROM results r
                   JOIN searches s ON s.id = r.search_id
                   WHERE s.user_id = ? AND r.state = 'visible' AND (? IS NULL OR s.kind = ?)
                   ORDER BY r.first_seen_at DESC, r.id DESC LIMIT ?""",
                (user_id, kind, kind, limit),
            ).fetchall()
        items = []
        for row in rows:
            item = self._result_dict(row)
            item["kind"] = row["search_kind"]
            item["first_seen_ts"] = row["first_seen_at"]
            items.append(item)
        return items

    def mark_seen(self, user_id: int, search_id: int) -> int:
        with self.db.tx() as conn:
            self._search_row(conn, user_id, search_id)
            now = self.clock()
            cur = conn.execute(
                "UPDATE results SET seen_at = ? WHERE search_id = ? AND state = 'visible' AND seen_at IS NULL",
                (now, search_id),
            )
            conn.execute("UPDATE searches SET last_viewed_at = ? WHERE id = ?", (now, search_id))
            return cur.rowcount

    def set_favourite(self, user_id: int, result_id: int, value: bool) -> dict:
        with self.db.tx() as conn:
            row = self._result_row(conn, user_id, result_id)
            if row["state"] != "visible":
                raise NotFound("Advertentie niet gevonden.")
            conn.execute(
                "UPDATE results SET favourite = ?, seen_at = COALESCE(seen_at, ?) WHERE id = ?",
                (int(bool(value)), self.clock(), result_id),
            )
            return self._result_dict(self._result_row(conn, user_id, result_id))

    def hide_result(self, user_id: int, result_id: int) -> None:
        """The wastebin: gone for good for this search (only the id is kept)."""
        with self.db.tx() as conn:
            self._result_row(conn, user_id, result_id)
            conn.execute(
                """UPDATE results SET state = 'hidden', favourite = 0, seen_at = COALESCE(seen_at, ?),
                       title = NULL, description = NULL, price = NULL, price_text = NULL,
                       link = NULL, image_url = NULL, city = NULL, details = NULL,
                       price_before = NULL, price_dropped_at = NULL
                   WHERE id = ?""",
                (self.clock(), result_id),
            )

    def summary(self, user_id: int) -> dict:
        """Counters for the notification badge (and later Home Assistant)."""
        searches = self.list_searches(user_id)
        return {
            "unseen_total": sum(s["unseen"] for s in searches),
            "searches": [
                {"id": s["id"], "query": s["query"], "kind": s["kind"], "unseen": s["unseen"]}
                for s in searches
            ],
        }

    @staticmethod
    def _result_row(conn: sqlite3.Connection, user_id: int, result_id: int) -> sqlite3.Row:
        row = conn.execute(
            """SELECT r.*, s.query AS search_query FROM results r
               JOIN searches s ON s.id = r.search_id WHERE r.id = ? AND s.user_id = ?""",
            (result_id, user_id),
        ).fetchone()
        if row is None:
            raise NotFound("Advertentie niet gevonden.")
        return row

    @staticmethod
    def _result_dict(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "search_id": row["search_id"],
            "search_query": row["search_query"],
            "listing_id": row["listing_id"],
            "title": row["title"],
            "description": row["description"],
            "price": row["price"],
            "price_text": row["price_text"],
            "price_known": bool(row["price_known"]),
            "link": row["link"],
            "image_url": row["image_url"],
            "city": row["city"],
            "listing_date": row["listing_date"],
            "details": row["details"],
            "price_before": row["price_before"],
            "price_dropped_at": iso(row["price_dropped_at"]),
            "first_seen_at": iso(row["first_seen_at"]),
            "is_new": row["seen_at"] is None,
            "favourite": bool(row["favourite"]),
        }

    # ----------------------------------------------------------------- ingest

    def ingest(self, feed_id: int, listings: list[Listing], mode: str, now: float | None = None,
               new_focus_results: list[dict] | None = None) -> int:
        """Store what a fetch found, for every active search on the feed.

        A search that still needs its baseline takes a *full* fetch as already seen
        (so adding a search does not announce 100 old ads). Returns the number of
        listings that are new (unseen) for at least one search.

        If ``new_focus_results`` is a list, every new result of a *focus* is appended to it
        (with the owner's name), for notifications.
        """
        now = self.clock() if now is None else now
        new_total = 0
        with self.db.tx() as conn:
            searches = conn.execute(
                """SELECT s.id, s.user_id, s.baseline_pending, s.kind, s.query, u.name AS user_name
                   FROM searches s JOIN users u ON u.id = s.user_id
                   WHERE s.feed_id = ? AND s.active = 1""",
                (feed_id,),
            ).fetchall()
            for search in searches:
                baseline = bool(search["baseline_pending"])
                if baseline and mode != "full":
                    continue  # wait for a full fetch
                for listing in listings:
                    existing = conn.execute(
                        """SELECT id, state, price, price_known, price_before,
                                  price_dropped_at AS _dropped_at FROM results
                           WHERE search_id = ? AND listing_id = ?""",
                        (search["id"], listing.id),
                    ).fetchone()
                    if existing is None:
                        conn.execute(
                            """INSERT INTO results (search_id, listing_id, title, description, price,
                                   price_text, price_known, link, image_url, city, listing_date,
                                   first_seen_at, seen_at, details)
                               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                            (
                                search["id"], listing.id, listing.title, listing.description,
                                listing.price, listing.price_text, int(listing.price_known), listing.link,
                                listing.image_url, listing.city, listing.date, now,
                                now if baseline else None, listing.details,
                            ),
                        )
                        if not baseline:
                            new_total += 1
                            if (new_focus_results is not None and search["kind"] == "focus"
                                    and not self._already_known(conn, search, listing.id)):
                                new_focus_results.append({
                                    "search_id": search["id"], "search_query": search["query"],
                                    "user_name": search["user_name"],
                                    "listing_id": listing.id, "title": listing.title,
                                    "price_text": listing.price_text, "link": listing.link,
                                    "image_url": listing.image_url, "city": listing.city,
                                    "description": listing.description,
                                })
                    elif existing["state"] == "visible":
                        price_before, dropped_at = self._price_change(existing, listing, now)
                        conn.execute(
                            """UPDATE results SET title = ?, price = ?, price_text = ?, price_known = ?,
                                   image_url = ?, details = COALESCE(?, details),
                                   price_before = ?, price_dropped_at = ? WHERE id = ?""",
                            (listing.title, listing.price, listing.price_text, int(listing.price_known),
                             listing.image_url, listing.details, price_before, dropped_at, existing["id"]),
                        )
                if baseline:
                    conn.execute("UPDATE searches SET baseline_pending = 0 WHERE id = ?", (search["id"],))
        return new_total

    @staticmethod
    def _price_change(existing: sqlite3.Row, listing: Listing, now: float) -> tuple[float | None, float | None]:
        """(price_before, price_dropped_at) after a fetch saw ``listing`` again.

        A lower real price marks a drop; ``price_before`` keeps the highest price seen before the
        drops, so two drops in a row show the whole reduction. Back at (or above) that price, or
        no real price any more: no longer a drop.
        """
        before, dropped_at = existing["price_before"], existing["_dropped_at"]
        old, new = existing["price"], listing.price
        if not listing.price_known or new is None:
            return None, None  # "Bieden", "Zie omschrijving": no amount to compare
        if not existing["price_known"] or old is None:
            return before, dropped_at  # nothing to compare with this time
        if new < old:
            return (before if before is not None else old), now
        if before is not None and new >= before:
            return None, None
        return before, dropped_at

    @staticmethod
    def _already_known(conn, search, listing_id: str) -> bool:
        """True if the same user already has this listing under another search.

        One ad often matches several searches (e.g. "sansui au-555a" and "sansui
        sr-939"); it still shows in each list, but is announced only once.
        """
        return conn.execute(
            """SELECT 1 FROM results WHERE listing_id = ? AND search_id IN
                   (SELECT id FROM searches WHERE user_id = ? AND id != ?) LIMIT 1""",
            (listing_id, search["user_id"], search["id"]),
        ).fetchone() is not None

    # ------------------------------------------------- scheduler support (SQL)

    def due_feed(self, now: float) -> dict | None:
        with self.db.tx() as conn:
            row = conn.execute(
                """SELECT * FROM feeds f
                   WHERE EXISTS (SELECT 1 FROM searches s WHERE s.feed_id = f.id AND s.active = 1)
                     AND f.next_due_at <= ? AND (f.backoff_until IS NULL OR f.backoff_until <= ?)
                   ORDER BY f.next_due_at LIMIT 1""",
                (now, now),
            ).fetchone()
        return dict(row) if row else None

    def feed_searches(self, feed_id: int) -> list[dict]:
        with self.db.tx() as conn:
            rows = conn.execute(
                "SELECT id, kind, interval_minutes FROM searches WHERE feed_id = ? AND active = 1",
                (feed_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def record_success(self, feed_id: int, now: float, mode: str, next_due_at: float, idle_runs: int,
                       total_results: int | None = None) -> None:
        with self.db.tx() as conn:
            if mode == "full" and total_results is not None:
                # Only a full fetch knows the real total; a window only counts its own period.
                conn.execute(
                    "UPDATE feeds SET total_results = ?, total_at = ? WHERE id = ?",
                    (total_results, now, feed_id),
                )
            conn.execute(
                """UPDATE feeds SET last_success_at = ?, last_full_at = CASE WHEN ? = 'full' THEN ? ELSE last_full_at END,
                       force_full = CASE WHEN ? = 'full' THEN 0 ELSE force_full END,
                       fail_count = 0, backoff_until = NULL, idle_runs = ?, next_due_at = ?,
                       last_status = 'ok', last_error = NULL
                   WHERE id = ?""",
                (now, mode, now, mode, idle_runs, next_due_at, feed_id),
            )

    def record_failure(self, feed_id: int, category: str, message: str, backoff_until: float) -> int:
        with self.db.tx() as conn:
            conn.execute(
                """UPDATE feeds SET fail_count = fail_count + 1, backoff_until = ?, next_due_at = ?,
                       last_status = ?, last_error = ? WHERE id = ?""",
                (backoff_until, backoff_until, category, message[:300], feed_id),
            )
            return conn.execute("SELECT fail_count FROM feeds WHERE id = ?", (feed_id,)).fetchone()[0]

    def log_request(self, ts: float, feed_id: int | None, mode: str | None, outcome: str,
                    http_status: int | None, results: int | None, requests: int, duration_ms: int) -> None:
        with self.db.tx() as conn:
            conn.execute(
                """INSERT INTO request_log (ts, feed_id, mode, outcome, http_status, results, requests, duration_ms)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (ts, feed_id, mode, outcome, http_status, results, requests, duration_ms),
            )

    def count_requests_since(self, since_ts: float) -> int:
        with self.db.tx() as conn:
            return conn.execute(
                "SELECT COALESCE(SUM(requests), 0) FROM request_log WHERE ts >= ?", (since_ts,)
            ).fetchone()[0]

    def last_request(self) -> dict | None:
        with self.db.tx() as conn:
            row = conn.execute("SELECT * FROM request_log ORDER BY ts DESC, id DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def get_state(self, key: str, default: str | None = None) -> str | None:
        with self.db.tx() as conn:
            row = conn.execute("SELECT value FROM system_state WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_state(self, key: str, value: str | None) -> None:
        with self.db.tx() as conn:
            if value is None:
                conn.execute("DELETE FROM system_state WHERE key = ?", (key,))
            else:
                conn.execute(
                    "INSERT INTO system_state (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value),
                )

    def housekeeping(self, now: float | None = None) -> dict:
        """Let seen, non-favourite results disappear and purge old bookkeeping."""
        now = self.clock() if now is None else now
        s = self.settings
        with self.db.tx() as conn:
            expired = conn.execute(
                """UPDATE results SET state = 'expired', title = NULL, description = NULL, price = NULL,
                       price_text = NULL, link = NULL, image_url = NULL, city = NULL,
                       details = NULL, price_before = NULL, price_dropped_at = NULL
                   WHERE state = 'visible' AND favourite = 0 AND seen_at IS NOT NULL AND seen_at < ?""",
                (now - s.seen_expire_days * 86400,),
            ).rowcount
            purged = conn.execute(
                "DELETE FROM results WHERE state != 'visible' AND first_seen_at < ?",
                (now - s.tombstone_days * 86400,),
            ).rowcount
            conn.execute("DELETE FROM request_log WHERE ts < ?", (now - s.log_days * 86400,))
            conn.execute(
                "DELETE FROM feeds WHERE NOT EXISTS (SELECT 1 FROM searches WHERE feed_id = feeds.id)"
            )
        return {"expired": expired, "purged": purged}

    def status(self, now: float | None = None) -> dict:
        now = self.clock() if now is None else now
        with self.db.tx() as conn:
            focus = conn.execute(
                "SELECT COUNT(*) FROM searches WHERE kind = 'focus' AND active = 1"
            ).fetchone()[0]
            feeds = conn.execute("SELECT COUNT(*) FROM feeds").fetchone()[0]
            backing_off = conn.execute(
                "SELECT COUNT(*) FROM feeds WHERE backoff_until IS NOT NULL AND backoff_until > ?", (now,)
            ).fetchone()[0]
        paused_until = float(self.get_state("global_pause_until", "0") or 0)
        last = self.last_request()
        return {
            "requests_last_hour": self.count_requests_since(now - 3600),
            "requests_last_24h": self.count_requests_since(now - 86400),
            "max_requests_per_hour": self.settings.max_requests_per_hour,
            "last_request": None if last is None else {
                "at": iso(last["ts"]), "outcome": last["outcome"],
                "http_status": last["http_status"], "mode": last["mode"],
            },
            "paused_until": iso(paused_until) if paused_until > now else None,
            "pause_reason": self.get_state("global_pause_reason") if paused_until > now else None,
            "focus": {"used": focus, "max": MAX_FOCUS},
            "feeds": {"total": feeds, "backing_off": backing_off},
            "windowed_fetch": self.settings.windowed_fetch,
        }
