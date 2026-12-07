"""Tests for the diagnostics download."""

from __future__ import annotations

import datetime
import json

from homeassistant.core import HomeAssistant

from custom_components.gabb_wireless.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import ENTRY_DATA, GABB_ID
from .test_init import REPORTED, make_entry, mock_api

# Every identifying, locating or dating value in the fixtures and the entry.
SENSITIVE = [
    "parent@example.com",
    "hunter2",
    "kept-refresh-token",
    "Sam",
    "Example",
    "sam01",
    "2015-01-01",
    "490154203237518",
    "5555550100",
    "10.0",
    "20.0",
    "210",
    "1781258400000",
    # ISO timestamps: created_at / updated_at and the line's activation_date.
    "2026-06-12T10:00:00",
    "2026-06-12",
    "2024-01-01T00:00:00",
    "2024-01-01",
    GABB_ID,
    "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
    "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
    "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
]


async def test_diagnostics_hold_only_the_allowed_fields(
    hass: HomeAssistant, freezer, lines, locations
) -> None:
    freezer.move_to(REPORTED + datetime.timedelta(minutes=7))
    # A field Gabb might add later must not show up by default.
    lines[0]["new_private_field"] = "surprise-value"
    locations[0]["new_private_field"] = "surprise-value"
    entry = make_entry(hass, data={**ENTRY_DATA, "refresh_token": "kept-refresh-token"})
    with mock_api(lines, locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    dumped = json.dumps(diagnostics)
    for value in [*SENSITIVE, "surprise-value"]:
        assert value not in dumped, f"{value} leaked into diagnostics"

    assert diagnostics == {
        "entry": {
            "version": 2,
            "minor_version": entry.minor_version,
            "options": {},
            "has_refresh_token": True,
        },
        "devices": [
            {
                "available": True,
                "missed_polls": 0,
                "line": {
                    "sku": "gabb-watch-3e-silver",
                    "productName": "Gabb Watch 3e Silver",
                    "status": "active",
                    "plan": "standard",
                    "exclude_smartcom": True,
                },
                "location": {
                    "shutdown": 0,
                    "battery_level": 88,
                    "plugged_in": 0,
                    "accuracy": 12.817,
                    "source": "child_endpoint",
                    "location_technology": "Geolocation_API",
                    "reason": "periodic, com.gabb.client.location.ShortLocationWorker",
                    "report_age_minutes": 7,
                },
            }
        ],
    }


async def test_diagnostics_for_a_device_without_a_report(
    hass: HomeAssistant, lines
) -> None:
    entry = make_entry(hass)
    with mock_api(lines, []):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["devices"][0]["location"] is None
    assert diagnostics["entry"]["has_refresh_token"] is False
