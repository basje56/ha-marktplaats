"""Pushmeldingen bij nieuwe advertenties van focus-zoekopdrachten, via de Home Assistant-app.

Elke minuut vraagt Home Assistant (thuis) aan de zoekdienst welke focus-zoekopdrachten iets nieuws hebben.
Dat is verkeer tussen Home Assistant en de zoekdienst (add-on); Marktplaats zelf merkt er niets van.
Een advertentie wordt per persoon maar één keer gemeld (onthouden in .storage).
Daarnaast: een melding als de prijs van een favoriet omlaag gaat (één keer per nieuwe prijs).
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import slugify

from .const import PANEL_URL_PATH

_LOGGER = logging.getLogger(__name__)
INTERVAL = timedelta(seconds=60)
MAX_PER_ROUND = 5          # meer nieuwe tegelijk = één samenvattende melding
KEEP = 2000                # zoveel gemelde advertenties per persoon onthouden


def notify_services(hass: HomeAssistant, user_id: str) -> list[str]:
    """notify-diensten van de telefoons (Home Assistant-app) van deze gebruiker."""
    found = []
    for entry in hass.config_entries.async_entries("mobile_app"):
        if entry.data.get("user_id") != user_id:
            continue
        service = f"mobile_app_{slugify(entry.data.get('device_name', ''))}"
        if hass.services.has_service("notify", service):
            found.append(service)
    return found


def euro(amount) -> str:
    """28944.0 -> '€ 28.944', 99.5 -> '€ 99,50'."""
    amount = float(amount)
    if amount == int(amount):
        return "€ " + f"{int(amount):,}".replace(",", ".")
    return "€ " + f"{amount:,.2f}".replace(",", "x").replace(".", ",").replace("x", ".")


def drop_message_for(r: dict) -> dict:
    """Melding voor een favoriet die goedkoper werd."""
    data = {"url": f"/{PANEL_URL_PATH}", "clickAction": f"/{PANEL_URL_PATH}",
            "group": "marktplaats", "tag": f"mp-drop-{r.get('id')}", "channel": "Marktplaats"}
    image = r.get("image_url")
    if isinstance(image, str) and image.startswith("https://"):
        data["image"] = image
    price = f"{euro(r['price'])} (was {euro(r['price_before'])})"
    return {
        "title": "Marktplaats: prijs verlaagd",
        "message": " · ".join(x for x in (r.get("title") or "(zonder titel)", price, r.get("city") or "") if x),
        "data": data,
    }


def message_for(r: dict) -> dict:
    """Melding voor één advertentie. Tikken opent het Marktplaats-scherm."""
    data = {"url": f"/{PANEL_URL_PATH}", "clickAction": f"/{PANEL_URL_PATH}",
            "group": "marktplaats", "tag": f"mp-{r.get('id')}", "channel": "Marktplaats"}
    image = r.get("image_url")
    if isinstance(image, str) and image.startswith("https://"):
        data["image"] = image
    price = r.get("price_text") or ""
    place = r.get("city") or ""
    return {
        "title": f"Marktplaats: {r['search_query']}" if r.get("search_query") else "Marktplaats",
        "message": " · ".join(x for x in (r.get("title") or "(zonder titel)", price, place) if x),
        "data": data,
    }


class PushNotifier:
    def __init__(self, hass: HomeAssistant, client, profiles) -> None:
        self.hass, self.client, self.profiles = hass, client, profiles
        self._store = Store(hass, 1, "marktplaats.notified")
        self._seen: dict[str, list[int]] = {}
        # Per persoon, per zoekopdracht: melding aan/uit (alleen wat afwijkt van de standaard).
        self._prefs: dict[str, dict[str, bool]] = {}
        # Zoekopdrachten waarvan de bestaande "nieuwe" advertenties al onthouden zijn (geen stortvloed na aanzetten).
        self._base: dict[str, list[int]] = {}
        # Per persoon: gemelde prijsverlagingen van favorieten, als "resultaat-id:prijs".
        self._drops: dict[str, list[str]] = {}
        self._unsub = None

    async def start(self) -> None:
        data = await self._store.async_load() or {}
        self._seen, self._prefs, self._base = data.get("seen", {}), data.get("prefs", {}), data.get("base", {})
        self._drops = data.get("drops", {})
        self._unsub = async_track_time_interval(self.hass, self._tick, INTERVAL)

    def stop(self) -> None:
        if self._unsub:
            self._unsub()

    async def _tick(self, _now=None) -> None:
        changed = False
        for user_id, profile_id in list(self.profiles.items()):
            try:
                changed |= await self._check_user(user_id, profile_id)
                changed |= await self._check_drops(user_id, profile_id)
            except Exception as err:  # noqa: BLE001 - de zoekdienst even niet bereikbaar mag niets stukmaken
                _LOGGER.debug("Meldingen voor %s overgeslagen: %s", user_id, err)
        if changed:
            await self._save()

    async def _save(self) -> None:
        await self._store.async_save({"seen": self._seen, "prefs": self._prefs, "base": self._base,
                                      "drops": self._drops})

    @staticmethod
    def enabled(prefs: dict, search: dict) -> bool:
        """Standaard: focus-zoekopdrachten aan, volgen uit."""
        return prefs.get(str(search["id"]), search.get("kind") == "focus")

    def prefs_for(self, user_id: str) -> dict[str, bool]:
        return dict(self._prefs.get(user_id, {}))

    async def set_pref(self, user_id: str, search_id: int, value: bool) -> None:
        self._prefs.setdefault(user_id, {})[str(search_id)] = bool(value)
        if not value and search_id in self._base.get(user_id, []):
            self._base[user_id].remove(search_id)
        await self._save()

    async def _check_drops(self, user_id: str, profile_id: int) -> bool:
        """Melding als een favoriet goedkoper werd. De eerste keer alleen onthouden wat er al is."""
        status, body = await self.client.raw("GET", "favourites", None, profile_id)
        if status != 200:
            return False
        dropped = [r for r in json.loads(body)
                   if r.get("price_before") is not None and r.get("price") is not None]
        keys = {f"{r['id']}:{r['price']}": r for r in dropped}
        first_time = user_id not in self._drops
        known = set(self._drops.get(user_id, []))
        fresh = [r for key, r in keys.items() if key not in known]
        if not fresh and not first_time:
            return False
        self._drops[user_id] = sorted(known | set(keys))[-KEEP:]
        if first_time:
            return True
        services = notify_services(self.hass, user_id)
        for service in services:
            for r in fresh[:MAX_PER_ROUND]:
                await self.hass.services.async_call("notify", service, drop_message_for(r), blocking=False)
        if services:
            _LOGGER.info("%d prijsverlaging(en) gemeld aan %s", min(len(fresh), MAX_PER_ROUND), ", ".join(services))
        return True

    async def _check_user(self, user_id: str, profile_id: int) -> bool:
        first_time = user_id not in self._seen
        seen = set(self._seen.get(user_id, []))
        status, body = await self.client.raw("GET", "searches", None, profile_id)
        if status != 200:
            return False
        prefs = self._prefs.get(user_id, {})
        base = set(self._base.get(user_id, []))
        base_before = set(base)
        wanted = [s for s in json.loads(body) if s.get("active") and self.enabled(prefs, s)]
        fresh, quiet = [], []
        for s in wanted:
            if not s.get("unseen") and s["id"] in base:
                continue
            status, body = await self.client.raw("GET", f"searches/{s['id']}/results", None, profile_id, "sort=newest")
            if status != 200:
                continue
            new = [r for r in json.loads(body) if r.get("is_new") and r.get("id") not in seen]
            # Net aangezet: wat er al lag alleen onthouden, niet melden.
            (fresh if s["id"] in base else quiet).extend(new)
            base.add(s["id"])
        self._base[user_id] = sorted(base)
        seen |= {r["id"] for r in quiet}
        if not fresh and not first_time:
            self._seen[user_id] = sorted(seen)[-KEEP:]
            return bool(quiet) or base != base_before  # alleen opslaan als er iets veranderde
        seen |= {r["id"] for r in fresh}
        self._seen[user_id] = sorted(seen)[-KEEP:]
        # Eerste keer voor deze persoon: alleen onthouden wat er al ligt, niet alles in één keer melden.
        if first_time or not fresh:
            return True
        services = notify_services(self.hass, user_id)
        if not services:
            return True
        messages = [message_for(r) for r in fresh[:MAX_PER_ROUND]]
        if len(fresh) > MAX_PER_ROUND:
            messages = messages[:MAX_PER_ROUND - 1] + [{
                "title": "Marktplaats", "message": f"Nog {len(fresh) - MAX_PER_ROUND + 1} nieuwe advertenties bij je focus-zoekopdrachten",
                "data": {"url": f"/{PANEL_URL_PATH}", "clickAction": f"/{PANEL_URL_PATH}", "group": "marktplaats"}}]
        for service in services:
            for msg in messages:
                await self.hass.services.async_call("notify", service, msg, blocking=False)
        _LOGGER.info("%d Marktplaats-melding(en) naar %s", len(messages), ", ".join(services))
        return True
