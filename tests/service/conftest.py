from datetime import datetime
from pathlib import Path
import random
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "marktplaats_service" / "app"))

from mp.config import Settings  # noqa: E402
from mp.db import Database  # noqa: E402
from mp.models import Listing  # noqa: E402
from mp.service import Service  # noqa: E402

# A Monday at noon, local time: not in the quiet hours.
NOON = datetime(2026, 1, 5, 12, 0, 0).timestamp()


class Clock:
    def __init__(self, start: float = NOON) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


def make_listing(listing_id: str, title: str | None = None, **kw) -> Listing:
    return Listing(
        id=listing_id,
        title=title or f"Advertentie {listing_id}",
        link=f"https://link.marktplaats.nl/{listing_id}",
        price=kw.pop("price", 10.0),
        price_text=kw.pop("price_text", "€ 10.00"),
        price_known=kw.pop("price_known", True),
        image_url=kw.pop("image_url", f"https://img/{listing_id}.jpg"),
        city=kw.pop("city", "Utrecht"),
        date=kw.pop("date", "2026-01-05"),
        description=kw.pop("description", None),
        details=kw.pop("details", None),
    )


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(db_path=tmp_path / "test.db")


@pytest.fixture
def service(settings, clock) -> Service:
    return Service(Database(settings.db_path), settings, clock)


@pytest.fixture
def user(service) -> dict:
    return service.create_user("Piet", "1012AB")


@pytest.fixture
def rng() -> random.Random:
    return random.Random(7)
