"""DataUpdateCoordinator for the Gabb Wireless integration."""

from __future__ import annotations

import datetime
import logging
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import GabbApiClient, GabbAuthError, GabbConnectionError
from .const import (
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    LINES_REFRESH_INTERVAL,
    MIN_SCAN_INTERVAL,
    MISSING_THRESHOLD,
)
from .models import GabbDevice, parse_report_time

_LOGGER = logging.getLogger(__name__)

type GabbConfigEntry = ConfigEntry[GabbDataUpdateCoordinator]


def _newest_per_device(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Keep the most recent location report for each gabb_id."""
    newest: dict[str, dict[str, Any]] = {}
    oldest = datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
    for record in records:
        gabb_id = str(record["gabb_id"])
        current = newest.get(gabb_id)
        if current is None or (parse_report_time(record) or oldest) > (
            parse_report_time(current) or oldest
        ):
            newest[gabb_id] = record
    return newest


class GabbDataUpdateCoordinator(DataUpdateCoordinator[dict[str, GabbDevice]]):
    """Polls the Gabb cloud and keeps one GabbDevice per line, keyed by gabb_id."""

    config_entry: GabbConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: GabbConfigEntry,
        client: GabbApiClient,
    ) -> None:
        """Initialize the coordinator with the configured update interval."""
        scan_interval = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        try:
            scan_interval = max(int(scan_interval), MIN_SCAN_INTERVAL)
        except (TypeError, ValueError):
            scan_interval = DEFAULT_SCAN_INTERVAL
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=scan_interval),
        )
        self.client = client
        self._lines: list[dict[str, Any]] | None = None
        self._lines_fetched: datetime.datetime | None = None
        self._devices: dict[str, GabbDevice] = {}

    async def _async_refresh_lines(self) -> None:
        """Fetch the account's lines at startup and then about once an hour."""
        now = dt_util.utcnow()
        if (
            self._lines is not None
            and self._lines_fetched is not None
            and now - self._lines_fetched < LINES_REFRESH_INTERVAL
        ):
            return
        try:
            self._lines = await self.client.async_get_lines()
        except GabbConnectionError:
            if self._lines is None:
                raise
            # The cached list is still good enough to keep reporting locations.
            _LOGGER.debug("Could not refresh the Gabb device list; using the last one")
            return
        self._lines_fetched = now

    async def _async_update_data(self) -> dict[str, GabbDevice]:
        """Fetch lines (when due) and the latest location reports."""
        try:
            await self._async_refresh_lines()
            records = await self.client.async_get_locations()
        except GabbAuthError as err:
            raise ConfigEntryAuthFailed(
                "Gabb Wireless credentials are no longer valid"
            ) from err
        except GabbConnectionError as err:
            raise UpdateFailed(f"Error communicating with the Gabb API: {err}") from err

        locations = _newest_per_device(records)
        devices: dict[str, GabbDevice] = {}
        for line in self._lines or []:
            gabb_id = str(line["gabb_id"])
            device = self._devices.get(gabb_id) or GabbDevice(gabb_id=gabb_id, line=line)
            device.line = line
            location = locations.get(gabb_id)
            if location is not None:
                device.set_location(location)
                device.missed_polls = 0
                device.available = True
            else:
                device.missed_polls += 1
                if device.missed_polls >= MISSING_THRESHOLD:
                    if device.available:
                        _LOGGER.debug(
                            "A Gabb device was missing from %s location responses "
                            "in a row; its location entities go unavailable",
                            device.missed_polls,
                        )
                    device.available = False
            devices[gabb_id] = device

        self._devices = devices
        return devices
