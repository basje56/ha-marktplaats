"""Set up through Settings › Devices & services › Add integration › Marktplaats."""
from __future__ import annotations

import logging
import re

import aiohttp
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import ADDON_PORT, ADDON_SLUG, CONF_HOME_ZIP, CONF_URL, DOMAIN

_LOGGER = logging.getLogger(__name__)
ZIP_RE = re.compile(r"^\d{4}\s?[A-Za-z]{2}$")


async def _addon_urls(hass) -> list[str]:
    """Addresses where the search service add-on can be, best guess first."""
    urls: list[str] = []
    try:
        from homeassistant.components.hassio import get_supervisor_client, is_hassio

        if is_hassio(hass):
            for addon in await get_supervisor_client(hass).addons.list():
                if addon.slug == ADDON_SLUG or addon.slug.endswith(f"_{ADDON_SLUG}"):
                    urls.append(f"http://{addon.slug.replace('_', '-')}:{ADDON_PORT}")
    except Exception as err:  # noqa: BLE001 - no Supervisor (Docker/Core install) or older HA
        _LOGGER.debug("Could not list add-ons: %s", err)
    fallback = f"http://local-{ADDON_SLUG}:{ADDON_PORT}"
    if fallback not in urls:
        urls.append(fallback)
    return urls


async def _reachable(hass, url: str) -> bool:
    try:
        session = async_get_clientsession(hass)
        async with session.get(f"{url}/api/config", timeout=aiohttp.ClientTimeout(total=10)) as resp:
            return resp.status == 200 and "max_focus" in (await resp.json())
    except Exception:  # noqa: BLE001 - any error means: not reachable
        return False


class MarktplaatsConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        errors = {}
        if user_input is not None:
            url = user_input[CONF_URL].strip().rstrip("/")
            home_zip = re.sub(r"\s+", "", user_input.get(CONF_HOME_ZIP, "") or "").upper()
            if home_zip and not ZIP_RE.match(home_zip):
                errors[CONF_HOME_ZIP] = "invalid_zip"
            elif not await _reachable(self.hass, url):
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(
                    title="Marktplaats", data={CONF_URL: url, CONF_HOME_ZIP: home_zip}
                )
            default_url = url
        else:
            candidates = await _addon_urls(self.hass)
            default_url = candidates[0]
            for candidate in candidates:
                if await _reachable(self.hass, candidate):
                    default_url = candidate
                    break
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required(CONF_URL, default=default_url): str,
                vol.Optional(CONF_HOME_ZIP, default=""): str,
            }),
            errors=errors,
        )
