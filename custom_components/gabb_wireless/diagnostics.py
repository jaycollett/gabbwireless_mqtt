"""Diagnostics support for the Gabb Wireless integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .coordinator import GabbConfigEntry

# Everything that identifies the account, a child or a device, or says where
# a device is. The account's security PIN never reaches this point (only
# sign-in responses carry it and those are not kept), but it is listed anyway.
TO_REDACT = {
    CONF_USERNAME,
    CONF_PASSWORD,
    "access_token",
    "refresh_token",
    "token",
    "security_pin",
    "email",
    "first_name",
    "last_name",
    "birthDate",
    "birthday",
    "profile_image",
    "phone_number",
    "mdn",
    "imei",
    "esn",
    "icc",
    "imsi",
    "id",
    "gabb_id",
    "family_id",
    "device_id",
    "line_id",
    "smartcom_device_id",
    "latitude",
    "longitude",
    "altitude",
    "timestamp",
    "origional_timezone",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: GabbConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    devices = [
        {
            "available": device.available,
            "missed_polls": device.missed_polls,
            "line": async_redact_data(device.line, TO_REDACT),
            "location": (
                async_redact_data(device.location, TO_REDACT)
                if device.location is not None
                else None
            ),
        }
        for device in (coordinator.data or {}).values()
    ]
    return {
        "entry": {
            "version": entry.version,
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "devices": devices,
    }
