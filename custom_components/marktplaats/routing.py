"""Which requests the panel may pass on to the search service.

Kept apart from Home Assistant so it can be tested on its own. Only what is listed here
goes through; the list of all profiles and other people's profiles stay out of reach.
"""
from __future__ import annotations

import re

# (method, pattern) on the path after /api/marktplaats/
_ALLOWED: list[tuple[str, re.Pattern[str]]] = [
    ("GET", re.compile(r"config")),
    ("GET", re.compile(r"status")),
    ("GET", re.compile(r"summary")),
    ("GET", re.compile(r"favourites")),
    ("GET", re.compile(r"searches")),
    ("POST", re.compile(r"searches")),
    ("PATCH", re.compile(r"searches/\d+")),
    ("DELETE", re.compile(r"searches/\d+")),
    ("GET", re.compile(r"searches/\d+/results")),
    ("POST", re.compile(r"searches/\d+/(check|seen)")),
    ("POST", re.compile(r"results/\d+/(favourite|hide)")),
]

# Own profile: "me" becomes the number of this user's profile.
_ME = re.compile(r"users/me")


def target(method: str, path: str, profile_id: int) -> str | None:
    """Path on the search service (without /api/) for this request, or None if not allowed."""
    method = method.upper()
    path = path.strip("/")
    if _ME.fullmatch(path):
        return f"users/{profile_id}" if method in ("GET", "PATCH") else None
    for allowed_method, pattern in _ALLOWED:
        if method == allowed_method and pattern.fullmatch(path):
            return path
    return None


def display_name(ha_name: str) -> str:
    """Name for a new profile: 'anne-marie' becomes 'Anne-Marie'."""
    return "-".join(part[:1].upper() + part[1:] for part in ha_name.strip().split("-")) or "Gebruiker"
