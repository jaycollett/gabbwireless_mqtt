"""Diagnostics support for the Gabb Wireless integration."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import CONF_REFRESH_TOKEN
from .coordinator import GabbConfigEntry
from .models import GabbDevice

# Diagnostics are built from these fields and nothing else. The API records
# are full of things that identify a child or say where a device is (names,
# numbers, ids, coordinates, timestamps), and a list of fields to hide would
# miss whatever Gabb adds next.
LINE_FIELDS = ("sku", "productName", "status", "plan", "exclude_smartcom")
LOCATION_FIELDS = (
    "shutdown",
    "battery_level",
    "plugged_in",
    "accuracy",
    "source",
    "location_technology",
    "reason",
)


def _pick(record: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    """Copy the listed fields, keeping plain values only."""
    return {
        key: record[key]
        for key in fields
        if key in record and isinstance(record[key], (str, int, float, bool, type(None)))
    }


def _device_diagnostics(device: GabbDevice) -> dict[str, Any]:
    location: dict[str, Any] | None = None
    if device.location is not None:
        location = _pick(device.location, LOCATION_FIELDS)
        # How old the report is, in place of when it was made.
        report_time = device.report_time
        location["report_age_minutes"] = (
            None
            if report_time is None
            else round((dt_util.utcnow() - report_time).total_seconds() / 60)
        )
    return {
        "available": device.available,
        "missed_polls": device.missed_polls,
        "line": _pick(device.line, LINE_FIELDS),
        "location": location,
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: GabbConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    return {
        "entry": {
            "version": entry.version,
            "minor_version": entry.minor_version,
            "options": dict(entry.options),
            "has_refresh_token": bool(entry.data.get(CONF_REFRESH_TOKEN)),
        },
        "devices": [
            _device_diagnostics(device) for device in (coordinator.data or {}).values()
        ],
    }
