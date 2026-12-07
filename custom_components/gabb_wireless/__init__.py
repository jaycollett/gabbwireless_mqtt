"""The Gabb Wireless integration."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import GabbApiClient
from .coordinator import GabbConfigEntry, GabbDataUpdateCoordinator
from .migration import async_migrate_legacy_registry

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.DEVICE_TRACKER,
    Platform.SENSOR,
]

# Version 1 entries were created by the 0.4.x releases (FiLIP service).
# Version 2 entries use the Gabb cloud API. The stored data is the same.
ENTRY_VERSION = 2


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Bring an older config entry up to the current version.

    The credentials carry over unchanged, so this only bumps the version and
    can be run any number of times. Old registry entries are dealt with in
    ``async_setup_entry``, once the account's devices are known.
    """
    if entry.version > ENTRY_VERSION:
        _LOGGER.error(
            "Gabb Wireless config entry version %s is newer than this release "
            "supports (%s)",
            entry.version,
            ENTRY_VERSION,
        )
        return False
    if entry.version < ENTRY_VERSION:
        hass.config_entries.async_update_entry(entry, version=ENTRY_VERSION)
        _LOGGER.debug("Migrated Gabb Wireless config entry to version %s", ENTRY_VERSION)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: GabbConfigEntry) -> bool:
    """Set up Gabb Wireless from a config entry."""
    client = GabbApiClient(
        username=entry.data[CONF_USERNAME],
        password=entry.data[CONF_PASSWORD],
        session=async_get_clientsession(hass),
    )
    coordinator = GabbDataUpdateCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()

    # Before any entity is created, so old and new entries never coexist and
    # new entities can take over the entity ids the old ones used.
    async_migrate_legacy_registry(hass, entry, coordinator.data)

    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_update_listener(hass: HomeAssistant, entry: GabbConfigEntry) -> None:
    """Reload the config entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: GabbConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
