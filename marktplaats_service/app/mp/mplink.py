"""Read the filters out of a Marktplaats search link.

A search on marktplaats.nl puts everything in its link, for example::

    https://www.marktplaats.nl/l/auto-s/skoda/f/enyaq/13808/#q:iv+80|PriceCentsTo:3500000|mileageTo:125001

* path: category (``auto-s``), subcategory (``skoda``) and after ``/f/`` the chosen filter
  values (names, then their numbers joined with ``+``);
* after ``#``: ``key:value`` pairs separated by ``|``. ``q`` is the search text,
  ``<key>From`` / ``<key>To`` are ranges (price in cents, mileage, construction year, ...).

The result is plain data; the fetcher turns it into the request the website itself makes.
"""

from __future__ import annotations

import json
from importlib.resources import files
import re
import unicodedata
from urllib.parse import unquote, unquote_plus, urlsplit

MAX_LINK_LENGTH = 2000
MAX_ATTRIBUTES = 30
MAX_RANGES = 15
_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9]{0,40}$")
# Hash keys of the website that do not change which listings are found.
_IGNORED_KEYS = {
    "sortBy", "sortOrder", "Language", "searchInTitleAndDescription", "view", "offeredSince", "asSavedSearch",
}


class LinkError(ValueError):
    """The link is not a Marktplaats search link we understand."""


def slug(name: str) -> str:
    """'Auto's' -> 'auto-s', 'Citroën' -> 'citroen' (as marktplaats.nl writes them in links)."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


_CATEGORIES: tuple[dict, dict] | None = None


def _categories() -> tuple[dict, dict]:
    """({l1 slug: (id, name)}, {(l1 name, l2 slug): (id, name)}) from the marktplaats library."""
    global _CATEGORIES  # noqa: PLW0603 - loaded once
    if _CATEGORIES is None:
        base = files("marktplaats")
        l1 = json.loads((base / "l1_categories.json").read_text(encoding="utf-8"))
        l2 = json.loads((base / "l2_categories.json").read_text(encoding="utf-8"))
        _CATEGORIES = (
            {slug(c["name"]): (c["id"], c["name"]) for c in l1.values()},
            {(c["parent"], slug(c["name"])): (c["id"], c["name"]) for c in l2.values()},
        )
    return _CATEGORIES


def _int(value: str, what: str) -> int | None:
    value = value.strip()
    if value in ("", "null"):
        return None
    if not re.fullmatch(r"\d{1,12}", value):
        raise LinkError(f"Onverwachte waarde voor {what} in de link: {value[:20]}")
    return int(value)


def parse_link(link: str) -> dict:
    """Filters of a marktplaats.nl search link.

    Returns ``{"query", "price_min", "price_max", "filters"}``; ``filters`` holds what the
    request needs (``l1``, ``l2``, ``attr_ids``, ``ranges``) plus a readable ``label``.
    """
    link = (link or "").strip()
    if len(link) > MAX_LINK_LENGTH:
        raise LinkError("De link is te lang.")
    parts = urlsplit(link)
    if parts.scheme not in ("http", "https") or parts.hostname not in ("www.marktplaats.nl", "marktplaats.nl"):
        raise LinkError("Plak een zoeklink van www.marktplaats.nl.")

    segments = [unquote(s) for s in parts.path.split("/") if s]
    l1_by_slug, l2_by_key = _categories()
    l1 = None
    l2: list[int] = []
    names: list[str] = []
    attr_ids: list[int] = []
    attr_names: list[str] = []
    query = None

    if segments[:1] == ["q"] and len(segments) >= 2:
        query = segments[1].replace("+", " ")
        rest = segments[2:]
    elif segments[:1] == ["l"] and len(segments) >= 2:
        found = l1_by_slug.get(segments[1])
        if found is None:
            raise LinkError(f"Onbekende categorie in de link: {segments[1]}")
        l1, l1_name = found
        names.append(l1_name)
        rest = segments[2:]
        if rest and rest[0] not in ("f", "p", "q"):
            sub = l2_by_key.get((l1_name, rest[0]))
            if sub is None:
                raise LinkError(f"Onbekende subcategorie in de link: {rest[0]}")
            l2.append(sub[0])
            names.append(sub[1])
            rest = rest[1:]
    else:
        raise LinkError("Dit is geen zoeklink. Open een zoekresultaat op marktplaats.nl en kopieer die link.")

    i = 0
    while i < len(rest):
        if rest[i] == "f":
            if i + 2 >= len(rest) or not re.fullmatch(r"\d+(\+\d+)*", rest[i + 2]):
                raise LinkError("De filters in de link worden niet herkend.")
            attr_names.extend(n for n in rest[i + 1].split("+") if n)
            attr_ids.extend(int(n) for n in rest[i + 2].split("+"))
            i += 3
        elif rest[i] in ("p", "q") and i + 1 < len(rest):
            if rest[i] == "q":
                query = rest[i + 1].replace("+", " ")
            i += 2  # p = page number: not a filter
        else:
            i += 1

    ranges: dict[str, list] = {}
    ignored: list[str] = []
    price_min = price_max = None
    for item in unquote_plus(parts.fragment).split("|"):
        if ":" not in item:
            continue
        key, value = item.split(":", 1)
        if key == "q":
            query = value
        elif key in ("PriceCentsFrom", "PriceCentsTo"):
            cents = _int(value, "prijs")
            euros = None if cents is None else cents // 100
            if key.endswith("From"):
                price_min = euros
            else:
                price_max = euros
        elif key in ("postcode", "distanceMeters") or key in _IGNORED_KEYS:
            continue  # distance comes from the profile's postcode and the form
        elif key.endswith(("From", "To")) and _KEY_RE.match(key):
            name = key[:-4] if key.endswith("From") else key[:-2]
            bounds = ranges.setdefault(name, [None, None])
            bounds[0 if key.endswith("From") else 1] = _int(value, name)
        else:
            ignored.append(key[:40])

    if len(attr_ids) > MAX_ATTRIBUTES or len(ranges) > MAX_RANGES:
        raise LinkError("De link heeft te veel filters.")
    ranges = {k: v for k, v in ranges.items() if v != [None, None]}
    query = re.sub(r"\s+", " ", query or "").strip() or None

    label_parts = []
    nice = {"mileage": "km-stand", "constructionYear": "bouwjaar"}
    if names:
        label_parts.append(" › ".join(names))
    if attr_names:
        label_parts.append(", ".join(n.replace("-", " ") for n in attr_names))
    for key, (low, high) in sorted(ranges.items()):
        name = nice.get(key, key)
        if low is not None and high is not None:
            label_parts.append(f"{name} {low}–{high}")
        elif low is not None:
            label_parts.append(f"{name} vanaf {low}")
        else:
            label_parts.append(f"{name} tot {high}")
    if ignored:
        label_parts.append("genegeerd: " + ", ".join(ignored))

    return {
        "query": query,
        "price_min": price_min,
        "price_max": price_max,
        "filters": {
            "l1": l1,
            "l2": l2,
            "attr_ids": sorted(set(attr_ids)),
            "ranges": [[k, *v] for k, v in sorted(ranges.items())],
            "label": " · ".join(label_parts),
        },
    }


def request_params(filters: dict) -> dict:
    """Extra request parameters for the search API (on top of query, price, distance, ...)."""
    params: dict = {}
    if filters.get("l1"):
        params["l1CategoryId"] = str(filters["l1"])
    if filters.get("l2"):
        params["l2CategoryIds"] = ",".join(str(i) for i in filters["l2"])
    if filters.get("attr_ids"):
        params["attributesById[]"] = [int(i) for i in filters["attr_ids"]]
    ranges = [f"{k}:{'null' if lo is None else int(lo)}:{'null' if hi is None else int(hi)}"
              for k, lo, hi in filters.get("ranges", [])]
    if ranges:
        params["attributeRanges[]"] = ranges
    return params
