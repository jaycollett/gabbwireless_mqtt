"""Tests for upgrading from the 0.4.x releases."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.gabb_wireless import async_migrate_entry
from custom_components.gabb_wireless.const import DOMAIN
from custom_components.gabb_wireless.migration import (
    LegacyDevice,
    _split_unique_id,
    async_migrate_legacy_registry,
    find_device,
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
    """A 1.x entry becomes 2.1 with the stored credentials intact."""
    entry = make_entry(hass, version=1)
    assert await async_migrate_entry(hass, entry)
    assert (entry.version, entry.minor_version) == (2, 1)
    assert entry.data == ENTRY_DATA
    # Running it again changes nothing.
    assert await async_migrate_entry(hass, entry)
    assert (entry.version, entry.minor_version) == (2, 1)
    assert entry.data == ENTRY_DATA


async def test_migrate_entry_refuses_newer_version(hass: HomeAssistant) -> None:
    entry = make_entry(hass, version=3)
    assert not await async_migrate_entry(hass, entry)
    assert entry.version == 3


@pytest.mark.parametrize("smartcom_device_id", [None, "", 99999, "1234", "123456"])
async def test_unmatched_upgrade_replaces_old_entries_and_reuses_entity_ids(
    hass: HomeAssistant, lines, locations, smartcom_device_id
) -> None:
    """With no exact smartcom_device_id match, old entries are replaced.

    Covers a line already moved off FiLIP (null id) and ids that differ. No
    FiLIP-keyed entry is left and the new entities take over the entity ids.
    """
    lines[0]["smartcom_device_id"] = smartcom_device_id
    entry = make_entry(hass, version=1)
    old_device = add_legacy_registry_entries(hass, entry)

    with mock_api(lines, locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert (entry.version, entry.minor_version) == (2, 2)
    assert entry.data["username"] == ENTRY_DATA["username"]
    assert entry.data["password"] == ENTRY_DATA["password"]

    dev_reg = dr.async_get(hass)
    assert dev_reg.async_get(old_device.id) is None
    assert find_device(dev_reg, entry.entry_id, LEGACY_ID) is None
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


@pytest.mark.parametrize("smartcom_device_id", [12345, "12345", " 12345 "])
async def test_device_matched_by_smartcom_device_id_is_rekeyed_in_place(
    hass: HomeAssistant, lines, locations, smartcom_device_id
) -> None:
    """A line whose smartcom_device_id equals the old id keeps its entries."""
    lines[0]["smartcom_device_id"] = smartcom_device_id
    entry = make_entry(hass, version=1)
    old_device = add_legacy_registry_entries(hass, entry)
    registry = er.async_get(hass)
    registry.async_update_entity("sensor.sam_example_battery", name="Watch battery")
    old_ids = {
        key: registry.async_get(entity_id).id for _, key, entity_id in LEGACY_ENTITIES
    }

    with mock_api(lines, locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert (entry.version, entry.minor_version) == (2, 2)
    # Same device entry, now identified by the gabb_id.
    dev_reg = dr.async_get(hass)
    device = dev_reg.async_get(old_device.id)
    assert device is not None
    assert device.identifiers == {(DOMAIN, GABB_ID)}
    assert len(dr.async_entries_for_config_entry(dev_reg, entry.entry_id)) == 1

    for platform, key, entity_id in LEGACY_ENTITIES:
        entity = registry.async_get(entity_id)
        if key == "firmware_version":
            assert entity is None
            continue
        # Same registry entry, so history and customisations carry over.
        assert entity.id == old_ids[key]
        assert entity.unique_id == f"{DOMAIN}_{GABB_ID}_{key}"
    assert registry.async_get("sensor.sam_example_battery").name == "Watch battery"
    assert hass.states.get("sensor.sam_example_battery").state == "88"
    assert legacy_unique_ids(hass, entry) == []
    # No second copy of any entity: only the entities new in 1.0.0 were added.
    keys = sorted(
        entity.unique_id.removeprefix(f"{DOMAIN}_{GABB_ID}_")
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
    )
    assert keys == sorted(
        [key for _, key, _ in LEGACY_ENTITIES if key != "firmware_version"]
        + ["charging", "speed", "altitude", "signal_strength"]
    )


async def test_migration_logs_ids_only(
    hass: HomeAssistant, lines, locations, caplog
) -> None:
    """The log names which old device matched, without names or IMEIs."""
    lines[0]["smartcom_device_id"] = 111
    entry = make_entry(hass, version=1)
    add_legacy_registry_entries(hass, entry, "111")
    add_legacy_registry_entries(hass, entry, "222")
    with caplog.at_level("INFO"), mock_api(lines, locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    text = caplog.text
    assert "0.4.x device 111 matched a device on the Gabb cloud" in text
    assert GABB_ID not in text
    assert "0.4.x device 222 has no match" in text
    for private in ("Sam", "Example", "490154203237518", "5555550100", "hunter2"):
        assert private not in text


async def test_failed_sign_in_leaves_old_entries_for_after_reauth(
    hass: HomeAssistant, lines, locations
) -> None:
    """An auth failure during the upgrade touches nothing; reauth finishes it."""
    from custom_components.gabb_wireless.api import GabbAuthError

    entry = make_entry(hass, version=1)
    add_legacy_registry_entries(hass, entry)
    before = sorted(legacy_unique_ids(hass, entry))

    with mock_api(lines, locations) as (get_lines, _):
        get_lines.side_effect = GabbAuthError
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.SETUP_ERROR
        assert (entry.version, entry.minor_version) == (2, 1)
        assert sorted(legacy_unique_ids(hass, entry)) == before
        assert find_device(dr.async_get(hass), entry.entry_id, LEGACY_ID)
        flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        assert len(flows) == 1

        # Reauth succeeds and reloads the entry; the cleanup now runs.
        get_lines.side_effect = None
        with patch(
            "custom_components.gabb_wireless.config_flow.GabbApiClient.async_login"
        ):
            result = await hass.config_entries.flow.async_configure(
                flows[0]["flow_id"], {"password": "new"}
            )
            await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert entry.state is ConfigEntryState.LOADED
    assert (entry.version, entry.minor_version) == (2, 2)
    assert legacy_unique_ids(hass, entry) == []


async def test_registry_migration_runs_once(
    hass: HomeAssistant, lines, locations
) -> None:
    """Once an entry is at 2.2 the registry cleanup is not run again."""
    entry = make_entry(hass, version=1)
    with mock_api(lines, locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        with patch(
            "custom_components.gabb_wireless.async_migrate_legacy_registry"
        ) as cleanup:
            await hass.config_entries.async_reload(entry.entry_id)
            await hass.async_block_till_done()
    cleanup.assert_not_called()
    assert entry.state is ConfigEntryState.LOADED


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


def _cloud(lines, **line_updates) -> dict[str, GabbDevice]:
    line = dict(lines[0], **line_updates)
    return {GABB_ID: GabbDevice(gabb_id=GABB_ID, line=line)}


@pytest.mark.parametrize(
    ("smartcom_device_id", "expected"),
    [
        (12345, {LEGACY_ID: GABB_ID}),
        ("12345", {LEGACY_ID: GABB_ID}),
        (None, {}),
        ("", {}),
        (True, {}),
        (1234, {}),
        ("012345", {}),
    ],
)
def test_matcher_needs_an_exact_smartcom_device_id(
    lines, smartcom_device_id, expected
) -> None:
    legacy = [LegacyDevice(legacy_id=LEGACY_ID, name="Sam Example")]
    devices = _cloud(lines, smartcom_device_id=smartcom_device_id)
    assert match_legacy_devices(legacy, devices) == expected


def test_matcher_ignores_names_and_sole_devices(lines) -> None:
    """One old device and one new device with the same name is not a match."""
    legacy = [LegacyDevice(legacy_id=LEGACY_ID, name="Sam Example")]
    devices = _cloud(lines, smartcom_device_id=None)
    assert devices[GABB_ID].name == "Sam Example"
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


def person_issue(hass: HomeAssistant, entry: MockConfigEntry):
    return ir.async_get(hass).async_get_issue(
        DOMAIN, f"person_tracker_removed_{entry.entry_id}"
    )


async def test_replaced_tracker_raises_a_repair_issue(
    hass: HomeAssistant, lines, locations
) -> None:
    """Home Assistant drops a removed tracker from people, so the user is told."""
    entry = make_entry(hass, version=1)
    add_legacy_registry_entries(hass, entry)
    assert person_issue(hass, entry) is None

    with mock_api(lines, locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    issue = person_issue(hass, entry)
    assert issue is not None
    assert issue.is_fixable is False
    assert issue.is_persistent is True
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.translation_key == "person_tracker_removed"
    assert issue.translation_placeholders == {"trackers": "device_tracker.sam_example"}


async def test_kept_tracker_raises_no_repair_issue(
    hass: HomeAssistant, lines, locations
) -> None:
    """A matched device keeps its tracker entry, so people are unaffected."""
    lines[0]["smartcom_device_id"] = int(LEGACY_ID)
    entry = make_entry(hass, version=1)
    add_legacy_registry_entries(hass, entry)
    with mock_api(lines, locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert person_issue(hass, entry) is None


async def test_fresh_install_raises_no_repair_issue(
    hass: HomeAssistant, lines, locations
) -> None:
    entry = make_entry(hass)
    with mock_api(lines, locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert person_issue(hass, entry) is None


def test_repair_issue_text_is_translated() -> None:
    import json
    from pathlib import Path

    component = Path(__file__).parent.parent / "custom_components" / DOMAIN
    for name in ("strings.json", "translations/en.json"):
        issue = json.loads((component / name).read_text())["issues"][
            "person_tracker_removed"
        ]
        assert issue["title"]
        assert "{trackers}" in issue["description"]


async def test_empty_line_list_does_not_remove_old_entries(
    hass: HomeAssistant, freezer, lines, locations
) -> None:
    """No lines on the first poll proves nothing: the old entries wait.

    When lines do show up, the old entries are dealt with before the new
    entities are added, so nothing ends up duplicated.
    """
    import datetime

    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    entry = make_entry(hass, version=1)
    old_device = add_legacy_registry_entries(hass, entry)
    before = sorted(legacy_unique_ids(hass, entry))

    with mock_api([], []) as (get_lines, get_locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert entry.state is ConfigEntryState.LOADED
        assert (entry.version, entry.minor_version) == (2, 1)
        assert sorted(legacy_unique_ids(hass, entry)) == before
        assert dr.async_get(hass).async_get(old_device.id) is not None
        assert person_issue(hass, entry) is None

        # An hour on, the line list is read again and now has the device.
        get_lines.return_value = lines
        get_locations.return_value = locations
        freezer.tick(datetime.timedelta(hours=1, seconds=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

    assert (entry.version, entry.minor_version) == (2, 2)
    assert legacy_unique_ids(hass, entry) == []
    registry = er.async_get(hass)
    for platform, key, entity_id in LEGACY_ENTITIES:
        if key != "firmware_version":
            assert (
                registry.async_get_entity_id(
                    platform, DOMAIN, f"{DOMAIN}_{GABB_ID}_{key}"
                )
                == entity_id
            )
    assert hass.states.get("sensor.sam_example_battery").state == "88"
