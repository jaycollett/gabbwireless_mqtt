"""Tests for upgrading from the 0.4.x releases."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.gabb_wireless import async_migrate_entry
from custom_components.gabb_wireless.const import DOMAIN
from custom_components.gabb_wireless.migration import (
    LegacyDevice,
    _split_unique_id,
    async_migrate_legacy_registry,
    match_legacy_devices,
)
from custom_components.gabb_wireless.models import GabbDevice

from .conftest import ENTRY_DATA, GABB_ID
from .test_init import make_entry, mock_api

LEGACY_ID = "12345"
# What 0.4.x registered per device: (platform, unique-id key, entity id).
LEGACY_ENTITIES = [
    ("device_tracker", "device_tracker", "device_tracker.sam_example"),
    ("sensor", "battery", "sensor.sam_example_battery"),
    ("sensor", "gps_date", "sensor.sam_example_last_gps_fix"),
    ("sensor", "phone_number", "sensor.sam_example_phone_number"),
    ("sensor", "imei", "sensor.sam_example_imei"),
    ("sensor", "firmware_version", "sensor.sam_example_firmware_version"),
    ("sensor", "device_type", "sensor.sam_example_device_type"),
    ("sensor", "model", "sensor.sam_example_model"),
    ("binary_sensor", "online", "binary_sensor.sam_example_connectivity"),
]


def add_legacy_registry_entries(
    hass: HomeAssistant, entry: MockConfigEntry, legacy_id: str = LEGACY_ID
) -> dr.DeviceEntry:
    """Register a device and entities the way 0.4.x did."""
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, legacy_id)},
        name="Sam Example",
        manufacturer="Gabb Wireless",
    )
    registry = er.async_get(hass)
    for platform, key, entity_id in LEGACY_ENTITIES:
        registry.async_get_or_create(
            platform,
            DOMAIN,
            f"{DOMAIN}_{legacy_id}_{key}",
            config_entry=entry,
            device_id=device.id,
            suggested_object_id=entity_id.split(".", 1)[1],
        )
    return device


def legacy_unique_ids(hass: HomeAssistant, entry: MockConfigEntry) -> list[str]:
    return [
        entity.unique_id
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if f"_{LEGACY_ID}_" in entity.unique_id
    ]


async def test_migrate_entry_bumps_version_and_keeps_credentials(
    hass: HomeAssistant,
) -> None:
    """Version 1 entries become version 2 with the stored credentials intact."""
    entry = make_entry(hass, version=1)
    assert await async_migrate_entry(hass, entry)
    assert entry.version == 2
    assert entry.data == ENTRY_DATA
    # Running it again changes nothing.
    assert await async_migrate_entry(hass, entry)
    assert entry.version == 2
    assert entry.data == ENTRY_DATA


async def test_migrate_entry_refuses_newer_version(hass: HomeAssistant) -> None:
    entry = make_entry(hass, version=3)
    assert not await async_migrate_entry(hass, entry)
    assert entry.version == 3


async def test_upgrade_replaces_old_entries_and_reuses_entity_ids(
    hass: HomeAssistant, lines, locations
) -> None:
    """After an upgrade no FiLIP-keyed entry is left and the entity ids carry over."""
    entry = make_entry(hass, version=1)
    old_device = add_legacy_registry_entries(hass, entry)

    with mock_api(lines, locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.version == 2
    assert entry.data == ENTRY_DATA

    dev_reg = dr.async_get(hass)
    assert dev_reg.async_get(old_device.id) is None
    assert dev_reg.async_get_device(identifiers={(DOMAIN, LEGACY_ID)}) is None
    devices = dr.async_entries_for_config_entry(dev_reg, entry.entry_id)
    assert [device.identifiers for device in devices] == [{(DOMAIN, GABB_ID)}]

    assert legacy_unique_ids(hass, entry) == []
    registry = er.async_get(hass)
    for platform, key, entity_id in LEGACY_ENTITIES:
        new_entity_id = registry.async_get_entity_id(
            platform, DOMAIN, f"{DOMAIN}_{GABB_ID}_{key}"
        )
        if key == "firmware_version":
            assert new_entity_id is None
            assert registry.async_get(entity_id) is None
        else:
            # The new entity took the slug the old one had; no "_2" suffix.
            assert new_entity_id == entity_id


async def test_upgrade_cleanup_waits_for_a_successful_first_refresh(
    hass: HomeAssistant, lines, locations
) -> None:
    """If the first poll fails, old entries are left alone until it works."""
    from custom_components.gabb_wireless.api import GabbConnectionError

    entry = make_entry(hass, version=1)
    add_legacy_registry_entries(hass, entry)

    with mock_api(lines, locations) as (get_lines, _):
        get_lines.side_effect = GabbConnectionError("down")
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.SETUP_RETRY
        assert len(legacy_unique_ids(hass, entry)) == len(LEGACY_ENTITIES)

        get_lines.side_effect = None
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert legacy_unique_ids(hass, entry) == []


async def test_registry_cleanup_is_idempotent(
    hass: HomeAssistant, lines, locations
) -> None:
    """A second run, and a reload, leave the migrated registry untouched."""
    entry = make_entry(hass, version=1)
    add_legacy_registry_entries(hass, entry)
    with mock_api(lines, locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        registry = er.async_get(hass)
        before = {
            entity.entity_id: entity.unique_id
            for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
        }
        async_migrate_legacy_registry(hass, entry, entry.runtime_data.data)
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        after = {
            entity.entity_id: entity.unique_id
            for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
        }
    assert after == before
    assert len(dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)) == 1


async def test_matched_device_is_rekeyed_in_place(
    hass: HomeAssistant, lines, locations
) -> None:
    """When the matcher pairs an old device, its registry entries are kept."""
    entry = make_entry(hass, version=1)
    old_device = add_legacy_registry_entries(hass, entry)
    registry = er.async_get(hass)
    registry.async_update_entity("sensor.sam_example_battery", name="Watch battery")
    old_ids = {
        key: registry.async_get(entity_id).id for _, key, entity_id in LEGACY_ENTITIES
    }

    with (
        mock_api(lines, locations),
        patch(
            "custom_components.gabb_wireless.migration.match_legacy_devices",
            return_value={LEGACY_ID: GABB_ID},
        ) as matcher,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    (candidates, devices), _ = matcher.call_args
    assert candidates == [LegacyDevice(legacy_id=LEGACY_ID, name="Sam Example")]
    assert set(devices) == {GABB_ID}

    # Same device entry, now identified by the gabb_id.
    device = dr.async_get(hass).async_get(old_device.id)
    assert device is not None
    assert device.identifiers == {(DOMAIN, GABB_ID)}

    for platform, key, entity_id in LEGACY_ENTITIES:
        entity = registry.async_get(entity_id)
        if key == "firmware_version":
            assert entity is None
            continue
        # Same registry entry (so history and customisations carry over).
        assert entity.id == old_ids[key]
        assert entity.unique_id == f"{DOMAIN}_{GABB_ID}_{key}"
    assert registry.async_get("sensor.sam_example_battery").name == "Watch battery"
    assert hass.states.get("sensor.sam_example_battery").state == "88"
    assert legacy_unique_ids(hass, entry) == []


async def test_match_onto_unknown_device_is_ignored(
    hass: HomeAssistant, lines, locations
) -> None:
    """A match that points at a gabb_id the account does not have is dropped."""
    entry = make_entry(hass, version=1)
    old_device = add_legacy_registry_entries(hass, entry)
    with (
        mock_api(lines, locations),
        patch(
            "custom_components.gabb_wireless.migration.match_legacy_devices",
            return_value={LEGACY_ID: "99999999-9999-4999-8999-999999999999"},
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert dr.async_get(hass).async_get(old_device.id) is None
    assert legacy_unique_ids(hass, entry) == []


async def test_two_old_devices_cannot_claim_the_same_new_device(
    hass: HomeAssistant, lines, locations
) -> None:
    entry = make_entry(hass, version=1)
    first = add_legacy_registry_entries(hass, entry, "111")
    second = add_legacy_registry_entries(hass, entry, "222")
    with (
        mock_api(lines, locations),
        patch(
            "custom_components.gabb_wireless.migration.match_legacy_devices",
            return_value={"111": GABB_ID, "222": GABB_ID},
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    dev_reg = dr.async_get(hass)
    assert dev_reg.async_get(first.id).identifiers == {(DOMAIN, GABB_ID)}
    assert dev_reg.async_get(second.id) is None
    assert len(dr.async_entries_for_config_entry(dev_reg, entry.entry_id)) == 1


def test_default_matcher_matches_nothing(lines) -> None:
    devices = {GABB_ID: GabbDevice(gabb_id=GABB_ID, line=lines[0])}
    legacy = [LegacyDevice(legacy_id=LEGACY_ID, name="Sam Example")]
    assert match_legacy_devices(legacy, devices) == {}


def test_split_unique_id() -> None:
    assert _split_unique_id("gabb_wireless_12345_device_tracker") == (
        "12345",
        "device_tracker",
    )
    assert _split_unique_id("gabb_wireless_12345_firmware_version") == (
        "12345",
        "firmware_version",
    )
    assert _split_unique_id(f"gabb_wireless_{GABB_ID}_battery") == (GABB_ID, "battery")
    assert _split_unique_id("gabb_wireless_12345_speed") is None
    assert _split_unique_id("other_12345_battery") is None
