"""Marktplaats (unofficial): saved searches as a panel in Home Assistant.

Home Assistant talks to the search service (the add-on); phones only talk to Home Assistant.
Every Home Assistant user gets a profile of their own in the search service.
The search service is the only part that talks to marktplaats.nl.
"""
from __future__ import annotations

import asyncio
import json
import logging
from http import HTTPStatus
from pathlib import Path

import aiohttp
from aiohttp import web

from homeassistant.components import panel_custom
from homeassistant.components.frontend import async_remove_panel
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store

from .const import (
    CONF_HOME_ZIP, CONF_URL, DOMAIN, PANEL_ELEMENT, PANEL_ICON, PANEL_TITLE, PANEL_URL_PATH,
    STATIC_URL, STORAGE_KEY, STORAGE_VERSION, TIMEOUT,
)
from .notify_push import PushNotifier
from .routing import display_name, target

_LOGGER = logging.getLogger(__name__)
VERSION = json.loads((Path(__file__).parent / "manifest.json").read_text())["version"]


class Profiles:
    """Which Home Assistant user has which profile in the search service (kept in .storage)."""

    def __init__(self, hass: HomeAssistant, home_zip: str = "") -> None:
        self._home_zip = home_zip
        self._store: Store = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._map: dict[str, int] = {}
        self._lock = asyncio.Lock()

    def items(self):
        return self._map.items()

    async def load(self) -> None:
        self._map = (await self._store.async_load() or {}).get("users", {})

    async def profile_for(self, client: "ServiceClient", user_id: str, user_name: str) -> int:
        async with self._lock:  # two tabs at once must not create two profiles
            if user_id in self._map:
                return self._map[user_id]
            # Profile names are unique in the search service: add a number when needed.
            existing = {str(p.get("name", "")).lower() for p in await client.json("GET", "users")}
            base = display_name(user_name)[:36]
            name, n = base, 2
            while name.lower() in existing:
                name, n = f"{base} {n}", n + 1
            created = await client.json("POST", "users", {"name": name, "home_zip": self._home_zip or None})
            found = created["id"]
            _LOGGER.info("New Marktplaats profile %s for %s", found, user_name)
            self._map[user_id] = found
            await self._store.async_save({"users": self._map})
            return found


class ServiceClient:
    """Requests to the search service."""

    def __init__(self, hass: HomeAssistant, base: str) -> None:
        self._session = async_get_clientsession(hass)
        self.base = base.rstrip("/")

    async def raw(self, method: str, path: str, body: bytes | None = None,
                  profile_id: int | None = None, query: str = "") -> tuple[int, bytes]:
        headers = {"Accept": "application/json"}
        if profile_id is not None:
            headers["X-User-Id"] = str(profile_id)
        if body:
            headers["Content-Type"] = "application/json"
        url = f"{self.base}/api/{path}" + (f"?{query}" if query else "")
        async with self._session.request(method, url, data=body, headers=headers,
                                         timeout=aiohttp.ClientTimeout(total=TIMEOUT)) as resp:
            return resp.status, await resp.read()

    async def json(self, method: str, path: str, payload: dict | None = None):
        status, data = await self.raw(method, path, json.dumps(payload).encode() if payload is not None else None)
        if status >= 400:
            raise RuntimeError(f"Search service returned {status} for {path}")
        return json.loads(data) if data else None


class MarktplaatsView(HomeAssistantView):
    """/api/marktplaats/<path>: logged-in users only, allowed requests only."""

    url = "/api/marktplaats/{path:.*}"
    name = "api:marktplaats"
    requires_auth = True

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def _handle(self, request: web.Request, path: str) -> web.Response:
        data = self.hass.data.get(DOMAIN)
        if not data:
            return self.json_message("Marktplaats is niet ingesteld.", HTTPStatus.SERVICE_UNAVAILABLE)
        user = request["hass_user"]
        if user is None or user.system_generated:
            return self.json_message("Niet toegestaan.", HTTPStatus.FORBIDDEN)
        client: ServiceClient = data["client"]
        try:
            profile_id = await data["profiles"].profile_for(client, user.id, user.name or "")
            # Notifications per search: kept in Home Assistant, not in the search service.
            clean = path.strip("/")
            if clean == "notify-prefs" and request.method == "GET":
                return self.json(data["notifier"].prefs_for(user.id))
            if clean.startswith("notify-prefs/") and request.method == "POST" and clean.split("/")[1].isdigit():
                body = await request.json()
                await data["notifier"].set_pref(user.id, int(clean.split("/")[1]), bool(body.get("value")))
                return self.json(data["notifier"].prefs_for(user.id))
            dest = target(request.method, path, profile_id)
            if dest is None:
                return self.json_message("Niet toegestaan.", HTTPStatus.FORBIDDEN)
            if request.method == "GET" and path.strip("/") == "users/me":
                me = next((p for p in await client.json("GET", "users") if p["id"] == profile_id), None)
                return self.json(me or {})
            body = await request.read() if request.method in ("POST", "PATCH") else None
            status, payload = await client.raw(request.method, dest, body or None, profile_id, request.query_string)
        except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError) as err:
            _LOGGER.warning("Search service not reachable: %s", err)
            return self.json_message("De zoekdienst is niet bereikbaar. Draait de add-on?", HTTPStatus.BAD_GATEWAY)
        return web.Response(status=status, body=payload or None,
                            content_type="application/json" if payload else None)

    async def get(self, request, path):
        return await self._handle(request, path)

    async def post(self, request, path):
        return await self._handle(request, path)

    async def patch(self, request, path):
        return await self._handle(request, path)

    async def delete(self, request, path):
        return await self._handle(request, path)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    profiles = Profiles(hass, entry.data.get(CONF_HOME_ZIP, ""))
    await profiles.load()
    client = ServiceClient(hass, entry.data[CONF_URL])
    notifier = PushNotifier(hass, client, profiles)
    await notifier.start()
    hass.data[DOMAIN] = {"client": client, "profiles": profiles, "notifier": notifier}

    # Proxy view and panel files: only once per Home Assistant start.
    if not hass.data.get(f"{DOMAIN}_http"):
        hass.http.register_view(MarktplaatsView(hass))
        await hass.http.async_register_static_paths([
            StaticPathConfig(STATIC_URL, str(Path(__file__).parent / "frontend"), cache_headers=False)
        ])
        hass.data[f"{DOMAIN}_http"] = True

    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name=PANEL_ELEMENT,
        sidebar_title=PANEL_TITLE,
        sidebar_icon=PANEL_ICON,
        module_url=f"{STATIC_URL}/marktplaats-panel.js?v={VERSION}",
        embed_iframe=False,
        require_admin=False,
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    async_remove_panel(hass, PANEL_URL_PATH)
    data = hass.data.pop(DOMAIN, None)
    if data:
        data["notifier"].stop()
    return True
