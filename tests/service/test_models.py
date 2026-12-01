from datetime import date
from types import SimpleNamespace

import pytest
from marktplaats.models import PriceType

from mp.models import Listing


def raw(price_type=None, text="€ 25.00", price=25.0):
    item = SimpleNamespace(
        id="m1", title="t", link="https://link/m1", price=price, description="d",
        location=SimpleNamespace(city="Utrecht"), date=date(2026, 1, 5), first_image=None,
    )
    item.price_as_string = lambda lang="en": text
    if price_type is not None:
        item.price_type = price_type
    return item


@pytest.mark.parametrize(
    ("price_type", "known"),
    [
        (PriceType.FIXED, True),
        (PriceType.BID_FROM, True),  # an asking price is shown next to the bidding option
        (PriceType.FREE, True),      # gratis really is 0
        (PriceType.BID, False),
        (PriceType.SEE_DESCRIPTION, False),
        (PriceType.TO_BE_AGREED_UPON, False),
        (PriceType.ON_REQUEST, False),
        (PriceType.EXCHANGE, False),
        (PriceType.RESERVED, False),
        (PriceType.UNKNOWN, False),
    ],
)
def test_price_known_follows_the_library_price_type(price_type, known):
    assert Listing.from_library(raw(price_type)).price_known is known


@pytest.mark.parametrize(
    ("text", "known"),
    [("€ 25.00", True), ("€ 0.00", True), ("Gratis", True), ("Bieden", False), ("Zie omschrijving", False), (None, False)],
)
def test_without_a_price_type_the_text_decides(text, known):
    assert Listing.from_library(raw(text=text)).price_known is known
