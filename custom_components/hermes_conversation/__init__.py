"""Hermes Conversation: Hermes Agent als Conversation-Agent für Home Assistant Assist."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_API_KEY, CONF_URL, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CONF_HANDOFF,
    CONF_REASONING_EFFORT,
    CONF_TIMEOUT,
    DEFAULT_HANDOFF,
    DEFAULT_REASONING_EFFORT,
    DEFAULT_TIMEOUT,
)
from .hermes_client import HermesClient

# Bis Minor-Version 1 war die Übergabe aufs Handy nach 15 s Schweigen der Default.
OLD_DEFAULT_HANDOFF = 15

PLATFORMS = [Platform.CONVERSATION]

type HermesConfigEntry = ConfigEntry[HermesClient]


async def async_setup_entry(hass: HomeAssistant, entry: HermesConfigEntry) -> bool:
    """Set up Hermes from a config entry.

    Ein nicht erreichbarer Hermes lässt das Setup bewusst NICHT scheitern: der Agent antwortet
    dann mit einer gesprochenen Fehlermeldung, und lokale Intents funktionieren weiter.
    """
    entry.runtime_data = HermesClient(
        async_get_clientsession(hass),
        entry.data[CONF_URL],
        entry.data[CONF_API_KEY],
        entry.options.get(CONF_TIMEOUT, DEFAULT_TIMEOUT),
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: HermesConfigEntry) -> bool:
    """1.1 → 1.2: Der alte Übergabe-Default (15 s) steht gespeichert in den Optionen — auf den neuen heben.

    Ein bewusst anders gewählter Wert bleibt.
    """
    if entry.version == 1 and entry.minor_version < 2:
        options = dict(entry.options)
        if options.get(CONF_HANDOFF) == OLD_DEFAULT_HANDOFF:
            options[CONF_HANDOFF] = DEFAULT_HANDOFF
        hass.config_entries.async_update_entry(entry, options=options, minor_version=2)
    if entry.version == 1 and entry.minor_version < 3:
        # 1.2 → 1.3: Der Denkaufwand galt für alle Sprachanfragen, jetzt nur noch für einfache — Recherchen bekommen
        # selbst mindestens "medium", Geschichten "high" (effort.py). Ein "medium" als Kompromiss für alles wird "low".
        options = dict(entry.options)
        if options.get(CONF_REASONING_EFFORT) == "medium":
            options[CONF_REASONING_EFFORT] = DEFAULT_REASONING_EFFORT
        hass.config_entries.async_update_entry(entry, options=options, minor_version=3)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HermesConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_reload(hass: HomeAssistant, entry: HermesConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
