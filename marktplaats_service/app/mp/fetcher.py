"""Talks to marktplaats.nl through the ``marktplaats`` library.

Blocking. Every failure becomes a ``FetchError`` with a *category* the scheduler
uses to decide how long to back off:

* ``blocked``      403 / 429: we are being told to slow down
* ``server``       5xx
* ``bad_response`` not JSON, unexpected structure, other 4xx
* ``network``      our own connection (timeout, DNS, ...): not marktplaats' fault
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import random
import re
import time
from typing import Callable

from .models import FeedSpec, Listing

MAX_EXCLUDE_TERMS = 20
MAX_TERM_LENGTH = 40


class FetchError(Exception):
    def __init__(self, category: str, message: str, http_status: int | None = None) -> None:
        super().__init__(message)
        self.category = category
        self.http_status = http_status


@dataclass
class FetchResult:
    listings: list[Listing] = field(default_factory=list)
    requests: int = 1
    truncated: bool = False  # windowed fetch still returned a full last page
    # How many listings marktplaats.nl has for the whole search. For a windowed fetch this
    # is only the count within the window, so only a full fetch's value is meaningful.
    total: int | None = None


def clean_exclude_terms(terms: list[str]) -> list[str]:
    """Normalise user input: strip quotes/dashes, collapse spaces, drop duplicates."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for term in terms:
        term = re.sub(r'["“”]', "", str(term))
        term = re.sub(r"\s+", " ", term).strip().lstrip("-+").strip()
        term = term[:MAX_TERM_LENGTH].strip()
        if term and term.casefold() not in seen:
            seen.add(term.casefold())
            cleaned.append(term)
    return cleaned[:MAX_EXCLUDE_TERMS]


def build_query(query: str, exclude: list[str]) -> str:
    """'fiets' + ['elektrisch', 'dames fiets'] -> 'fiets -elektrisch -"dames fiets"'.

    marktplaats.nl excludes the exact word only; variants must be listed separately.
    """
    parts = [re.sub(r"\s+", " ", query).strip()]
    for term in clean_exclude_terms(exclude):
        parts.append(f'-"{term}"' if " " in term else f"-{term}")
    return " ".join(parts)


def _status_category(status: int | None) -> str:
    if status in (403, 429):
        return "blocked"
    if status is not None and status >= 500:
        return "server"
    return "bad_response"


def classify_error(err: Exception) -> FetchError:
    """Map whatever the library / requests raised to a ``FetchError``."""
    import marktplaats  # noqa: PLC0415
    import requests  # noqa: PLC0415

    if isinstance(err, FetchError):
        return err
    if isinstance(err, requests.HTTPError):
        status = getattr(err.response, "status_code", None)
        return FetchError(_status_category(status), f"HTTP {status}", status)
    if isinstance(err, marktplaats.BadStatusCodeError):
        status = getattr(err.obj, "status_code", None)
        return FetchError(_status_category(status), f"HTTP {status}", status)
    if isinstance(err, marktplaats.JSONDecodeError):
        return FetchError("bad_response", "Geen JSON ontvangen (mogelijk een blokkadepagina)")
    if isinstance(err, (requests.Timeout, requests.ConnectionError)):
        return FetchError("network", f"Netwerkfout: {type(err).__name__}")
    if isinstance(err, requests.RequestException):
        return FetchError("network", f"Verzoekfout: {type(err).__name__}")
    if isinstance(err, (KeyError, ValueError, TypeError, AttributeError)):
        return FetchError("bad_response", f"Onverwacht antwoord: {type(err).__name__}: {err}")
    raise err  # a real bug: do not hide it behind a back-off


SEARCH_URL = "https://www.marktplaats.nl/lrp/api/search"


def _filtered_search(spec: FeedSpec, since: datetime | None, limit: int, offset: int):
    """The same request as ``marktplaats.SearchQuery``, plus the category, filters and ranges
    of a pasted search link (the library has no way to pass ranges other than the price).

    The answer is read by the library itself, so listings come out exactly as usual.
    """
    import json  # noqa: PLC0415
    import marktplaats  # noqa: PLC0415
    from marktplaats.query import get_price_cents  # noqa: PLC0415
    from marktplaats.utils import get_request  # noqa: PLC0415

    from .mplink import request_params  # noqa: PLC0415

    params: dict = {
        "limit": str(limit),
        "offset": str(offset),
        "query": spec.query,
        "searchInTitleAndDescription": "true",
        "viewOptions": "list-view",
        "distanceMeters": str(spec.distance_km * 1000 if spec.distance_km is not None else 1_000_000),
        "postcode": spec.zip_code or "",
        "sortBy": marktplaats.SortBy.DATE.value,
        "sortOrder": marktplaats.SortOrder.DESC.value,
    }
    extra = request_params(json.loads(spec.filters))
    ranges = list(extra.pop("attributeRanges[]", []))
    if spec.price_min is not None or spec.price_max is not None:
        ranges.insert(0, f"PriceCents:{get_price_cents(spec.price_min)}:{get_price_cents(spec.price_max)}")
    if ranges:
        params["attributeRanges[]"] = ranges
    if since is not None:
        params["attributesByKey[]"] = [f"offeredSince:{int(since.timestamp()) * 1000}"]
    params.update(extra)

    response = get_request(SEARCH_URL, params=params)
    response.raise_for_status()
    if response.status_code != 200:
        raise marktplaats.BadStatusCodeError("Received non-200 status code:", response)
    try:
        body = response.json()
    except ValueError as err:
        raise marktplaats.JSONDecodeError("Received invalid (non-json) response:", response.text) from err

    search = marktplaats.SearchQuery.__new__(marktplaats.SearchQuery)
    search.limit = limit
    search.response = response
    search.body_json = body
    search._set_query_data()  # noqa: SLF001 - library version is pinned in requirements.txt
    return search


def fetch_feed(
    spec: FeedSpec,
    since: datetime | None = None,
    *,
    page_size: int = 100,
    max_pages: int = 3,
    page_gap_seconds: tuple = (4, 8),
    sleep: Callable[[float], None] = time.sleep,
    rng: random.Random | None = None,
) -> FetchResult:
    """Run the search for ``spec`` (newest first).

    With ``since`` only listings offered after that moment are requested; a full
    page then triggers up to ``max_pages - 1`` extra requests (with a pause), and
    ``truncated`` is set if there would still be more.
    """
    import marktplaats  # noqa: PLC0415

    rng = rng or random.Random()
    if since is not None and since.tzinfo is None:
        since = since.replace(tzinfo=timezone.utc)

    listings: list[Listing] = []
    requests_made = 0
    truncated = False
    total: int | None = None
    max_pages = max_pages if since is not None else 1  # a full fetch is one request

    for page in range(max_pages):
        try:
            requests_made += 1
            if spec.filters:
                search = _filtered_search(spec, since, page_size, page * page_size)
            else:
                search = marktplaats.SearchQuery(
                    query=spec.query,
                    zip_code=spec.zip_code or "",
                    distance_km=spec.distance_km,
                    price_from=spec.price_min,
                    price_to=spec.price_max,
                    limit=page_size,
                    offset=page * page_size,
                    sort_by=marktplaats.SortBy.DATE,
                    sort_order=marktplaats.SortOrder.DESC,
                    offered_since=since,
                )
            page_listings = [Listing.from_library(item) for item in search.get_listings()]
        except Exception as err:  # noqa: BLE001 - classified, real bugs re-raised
            raise classify_error(err) from err

        if page == 0:
            count = getattr(search, "total_result_count", None)
            total = int(count) if isinstance(count, (int, float)) else None
        listings.extend(page_listings)
        if len(page_listings) < page_size:
            break
        if page + 1 == max_pages:
            truncated = since is not None
            break
        sleep(rng.uniform(*page_gap_seconds))

    return FetchResult(listings=listings, requests=requests_made, truncated=truncated, total=total)
