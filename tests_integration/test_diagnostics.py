"""Tests for the diagnostics download."""

from __future__ import annotations

import json

from homeassistant.core import HomeAssistant

from custom_components.gabb_wireless.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import GABB_ID
from .test_init import make_entry, mock_api

# Every identifying or locating value in the fixtures.
SENSITIVE = [
    "parent@example.com",
    "hunter2",
    "Sam",
    "Example",
    "sam01",
    "2015-01-01",
    "490154203237518",
    "5555550100",
    "35.1234",
    "-80.5678",
    "1781258400000",
    GABB_ID,
    "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
    "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
    "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
]


async def test_diagnostics_redacts_identifying_data(
    hass: HomeAssistant, lines, locations
) -> None:
    entry = make_entry(hass)
    with mock_api(lines, locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    dumped = json.dumps(diagnostics)
    for value in SENSITIVE:
        assert value not in dumped, f"{value} leaked into diagnostics"

    device = diagnostics["devices"][0]
    # Useful, non-identifying fields survive.
    assert device["available"] is True
    assert device["line"]["sku"] == "gabb-watch-3e-silver"
    assert device["line"]["exclude_smartcom"] is True
    assert device["location"]["battery_level"] == 88
    assert device["location"]["shutdown"] == 0
    assert diagnostics["entry"]["version"] == 2
