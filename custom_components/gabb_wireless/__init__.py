"""The Gabb Wireless integration."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import GabbApiClient
from .const import CONF_REFRESH_TOKEN, ENTRY_MINOR_VERSION, ENTRY_VERSION
from .coordinator import GabbConfigEntry, GabbDataUpdateCoordinator
from .migration import async_migrate_legacy_registry

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.DEVICE_TRACKER,
    Platform.SENSOR,
]


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Bring an older config entry up to the current version.

    A 1.x entry (0.4.x releases) becomes 2.1 with its credentials unchanged.
    That needs no network access and can be repeated safely. The step from
    2.1 to 2.2, dealing with the registry entries 0.4.x left behind, needs the
    account's devices and so happens in ``async_setup_entry``.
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
        hass.config_entries.async_update_entry(
            entry, version=ENTRY_VERSION, minor_version=1
        )
        _LOGGER.debug("Migrated Gabb Wireless config entry to version %s", ENTRY_VERSION)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: GabbConfigEntry) -> bool:
    """Set up Gabb Wireless from a config entry."""

    @callback
    def _store_refresh_token(token: str) -> None:
        """Keep the rotated refresh token so a restart needs no full sign-in."""
        if entry.data.get(CONF_REFRESH_TOKEN) != token:
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_REFRESH_TOKEN: token}
            )

    client = GabbApiClient(
        username=entry.data[CONF_USERNAME],
        password=entry.data[CONF_PASSWORD],
        session=async_get_clientsession(hass),
        refresh_token=entry.data.get(CONF_REFRESH_TOKEN),
        on_refresh_token=_store_refresh_token,
    )
    coordinator = GabbDataUpdateCoordinator(hass, entry, client)
    # A failed sign-in raises ConfigEntryAuthFailed here, before anything in
    # the registry has been touched, so the cleanup below runs after reauth.
    await coordinator.async_config_entry_first_refresh()

    @callback
    def _migrate_legacy_registry() -> None:
        """Deal with the 0.4.x registry entries, once the lines are known.

        Once per entry, and before any entity is created: old and new entries
        never coexist, and new entities can take over the entity ids the old
        ones used. An empty line list proves nothing about the old devices
        (the account may be mid-move), so the step waits for a poll that
        returns at least one line.
        """
        if entry.minor_version >= ENTRY_MINOR_VERSION or not coordinator.data:
            return
        async_migrate_legacy_registry(hass, entry, coordinator.data)
        hass.config_entries.async_update_entry(
            entry, minor_version=ENTRY_MINOR_VERSION
        )

    if entry.minor_version < ENTRY_MINOR_VERSION:
        _migrate_legacy_registry()
        # Registered before the platforms add their own listeners, and
        # listeners run in that order, so when lines first show up on a later
        # poll the old entries are dealt with before new entities are added.
        entry.async_on_unload(coordinator.async_add_listener(_migrate_legacy_registry))

    entry.runtime_data = coordinator
    options = dict(entry.options)

    async def _async_update_listener(
        hass: HomeAssistant, updated: GabbConfigEntry
    ) -> None:
        """Reload when the options change.

        The entry is also updated every time the refresh token rotates; that
        must not cause a reload.
        """
        if dict(updated.options) != options:
            await hass.config_entries.async_reload(updated.entry_id)

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: GabbConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
