"""Plain data classes shared by the fetcher and the service."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

DESCRIPTION_LIMIT = 255

# Listing attributes shown under the price, in this order (cars first, then the condition of
# other things). Marktplaats sends many more; these are the ones that help to compare.
DETAIL_KEYS = ("constructionYear", "mileage", "fuel", "transmission", "condition")
DETAIL_MAX = 120


def details_from(attributes: Any) -> str | None:
    """'2021 · 112.812 km · Elektrisch · Automaat' from the listing's attributes."""
    values: dict[str, str] = {}
    for item in attributes or []:
        if isinstance(item, dict) and isinstance(item.get("key"), str) and item.get("value") not in (None, ""):
            values.setdefault(item["key"], str(item["value"]).strip())
    parts = []
    for key in DETAIL_KEYS:
        value = values.get(key)
        if not value:
            continue
        if key == "mileage" and value.isdigit():
            value = f"{int(value):,} km".replace(",", ".")
        parts.append(value)
    text = " · ".join(parts)
    return text[:DETAIL_MAX] or None


def _price_known(raw: Any, price_text: str | None) -> bool:
    """Is there a real amount (a price, an asking price or 'gratis')?"""
    price_type = getattr(raw, "price_type", None)
    if price_type is not None:
        from marktplaats.models import PriceType  # noqa: PLC0415

        return price_type in (PriceType.FIXED, PriceType.BID_FROM, PriceType.FREE)
    # Not a library object (e.g. in tests): judge by the text.
    return bool(price_text) and (price_text.startswith("€") or price_text == "Gratis")


@dataclass(frozen=True)
class Listing:
    """One advertisement as returned by marktplaats.nl."""

    id: str
    title: str
    link: str
    price: float | None = None
    price_text: str | None = None
    # False for "Bieden", "Zie omschrijving", "Ruilen" ...: the library then reports 0, which
    # must not count as "cheapest" when sorting on price.
    price_known: bool = True
    image_url: str | None = None
    city: str | None = None
    date: str | None = None
    description: str | None = None
    details: str | None = None  # e.g. '2021 · 112.812 km · Elektrisch · Automaat'

    @classmethod
    def from_library(cls, raw: Any) -> "Listing":
        """Convert a ``marktplaats.Listing`` (duck-typed, so it is easy to fake)."""
        image = raw.first_image
        description = (raw.description or "").strip()
        if len(description) > DESCRIPTION_LIMIT:
            description = description[: DESCRIPTION_LIMIT - 1] + "…"
        price_text = raw.price_as_string(lang="nl")
        return cls(
            id=str(raw.id),
            title=raw.title,
            link=raw.link,
            price=raw.price,
            price_text=price_text,
            price_known=_price_known(raw, price_text),
            image_url=image.medium if image else None,
            city=raw.location.city if raw.location else None,
            date=raw.date.isoformat() if raw.date else None,
            description=description or None,
            details=details_from(getattr(raw, "attributes", None)),
        )


@dataclass(frozen=True)
class FeedSpec:
    """Everything that decides which request is sent to marktplaats.nl."""

    query: str  # including exclusions, e.g. 'fiets -elektrisch'
    zip_code: str | None = None
    distance_km: int | None = None
    price_min: int | None = None
    price_max: int | None = None
    # JSON from a pasted Marktplaats search link (category, filters, ranges), or None.
    filters: str | None = None
