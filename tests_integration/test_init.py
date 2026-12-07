"""Tests for config entry setup, entities and the coordinator."""

from __future__ import annotations

import datetime
import json
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.gabb_wireless.api import GabbAuthError, GabbConnectionError
from custom_components.gabb_wireless.const import DOMAIN, VERSION
from custom_components.gabb_wireless.migration import find_device

from .conftest import ENTRY_DATA, GABB_ID, token_response

CLIENT = "custom_components.gabb_wireless.api.GabbApiClient"
# The fixture's location report was made at this time.
REPORTED = datetime.datetime(2026, 6, 12, 10, 0, tzinfo=datetime.timezone.utc)
POLL = datetime.timedelta(seconds=300)


@contextmanager
def mock_api(lines, locations):
    """Patch the client's two data calls; yields the two mocks."""
    with (
        patch(f"{CLIENT}.async_get_lines", AsyncMock(return_value=lines)) as get_lines,
        patch(
            f"{CLIENT}.async_get_locations", AsyncMock(return_value=locations)
        ) as get_locations,
    ):
        yield get_lines, get_locations


def make_entry(hass: HomeAssistant, **kwargs) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="parent@example.com",
        data=kwargs.pop("data", ENTRY_DATA),
        version=kwargs.pop("version", 2),
        **kwargs,
    )
    entry.add_to_hass(hass)
    return entry


def state_of(hass: HomeAssistant, platform: str, key: str):
    """Return the state of the entity with the given unique-id key."""
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{DOMAIN}_{GABB_ID}_{key}"
    )
    assert entity_id is not None, f"no {platform} entity for {key}"
    return hass.states.get(entity_id)


async def poll(hass: HomeAssistant, freezer) -> None:
    freezer.tick(POLL)
    async_fire_time_changed(hass)
    # The scheduled refresh is a background task; wait for it as well.
    await hass.async_block_till_done(wait_background_tasks=True)


def test_version_constant_matches_manifest() -> None:
    manifest = json.loads(
        (
            Path(__file__).parent.parent
            / "custom_components"
            / DOMAIN
            / "manifest.json"
        ).read_text()
    )
    assert manifest["version"] == VERSION


async def test_setup_creates_entities(hass, freezer, lines, locations) -> None:
    """Setup creates the device and its entities, keyed on the gabb_id."""
    freezer.move_to(REPORTED + datetime.timedelta(minutes=5))
    entry = make_entry(hass)
    with mock_api(lines, locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    device = find_device(dr.async_get(hass), entry.entry_id, GABB_ID)
    assert device is not None
    assert device.name == "Sam Example"
    assert device.manufacturer == "Gabb Wireless"
    assert device.model == "Gabb Watch 3e Silver"
    assert device.model_id == "gabb-watch-3e-silver"

    tracker = state_of(hass, "device_tracker", "device_tracker")
    assert tracker.attributes["latitude"] == 10.0
    assert tracker.attributes["longitude"] == 20.0
    assert tracker.attributes["gps_accuracy"] == 12.817
    # Battery is the battery sensor's job; the tracker does not repeat it.
    assert "battery_level" not in tracker.attributes
    assert tracker.attributes["source"] == "child_endpoint"
    assert tracker.attributes["location_technology"] == "Geolocation_API"
    # Nothing identifying rides along as an attribute.
    assert not {"imei", "gabb_id", "device_id", "family_id"} & set(tracker.attributes)

    assert state_of(hass, "sensor", "battery").state == "88"
    assert state_of(hass, "sensor", "gps_date").state == "2026-06-12T10:00:00+00:00"
    assert state_of(hass, "sensor", "speed").state == "0.0"
    assert state_of(hass, "sensor", "phone_number").state == "5555550100"
    assert state_of(hass, "sensor", "imei").state == "490154203237518"
    assert state_of(hass, "sensor", "device_type").state == "gabb-watch-3e-silver"
    assert state_of(hass, "sensor", "model").state == "Gabb Watch 3e Silver"
    assert state_of(hass, "binary_sensor", "online").state == "on"
    assert state_of(hass, "binary_sensor", "charging").state == "off"

    registry = er.async_get(hass)
    # Altitude and signal strength exist but start disabled.
    for key in ("altitude", "signal_strength"):
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{DOMAIN}_{GABB_ID}_{key}"
        )
        assert registry.async_get(entity_id).disabled_by is not None
    # The firmware sensor is gone.
    assert (
        registry.async_get_entity_id(
            "sensor", DOMAIN, f"{DOMAIN}_{GABB_ID}_firmware_version"
        )
        is None
    )

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_online_goes_off_when_the_report_ages(
    hass, freezer, lines, locations
) -> None:
    """Online follows the report's own timestamp, not the time of the poll."""
    freezer.move_to(REPORTED + datetime.timedelta(minutes=38))
    entry = make_entry(hass)
    with mock_api(lines, locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert state_of(hass, "binary_sensor", "online").state == "on"

        await poll(hass, freezer)  # 43 minutes old
        assert state_of(hass, "binary_sensor", "online").state == "on"
        await poll(hass, freezer)  # 48 minutes old, same record
        assert state_of(hass, "binary_sensor", "online").state == "off"
        # The entity itself stays available: the device is still reported.
        assert state_of(hass, "sensor", "battery").state == "88"


async def test_online_off_when_shut_down(hass, freezer, lines, locations) -> None:
    freezer.move_to(REPORTED + datetime.timedelta(minutes=1))
    locations[0]["shutdown"] = 1
    locations[0]["plugged_in"] = 1
    entry = make_entry(hass)
    with mock_api(lines, locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert state_of(hass, "binary_sensor", "online").state == "off"
    assert state_of(hass, "binary_sensor", "charging").state == "on"


async def test_missing_device_keeps_last_location_for_three_polls(
    hass, freezer, lines, locations
) -> None:
    """A device absent from get-all goes unavailable on the third miss only."""
    freezer.move_to(REPORTED + datetime.timedelta(minutes=1))
    entry = make_entry(hass)
    with mock_api(lines, locations) as (_, get_locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        get_locations.return_value = []
        for _ in range(2):
            await poll(hass, freezer)
            tracker = state_of(hass, "device_tracker", "device_tracker")
            assert tracker.state != "unavailable"
            assert tracker.attributes["latitude"] == 10.0
            assert state_of(hass, "sensor", "battery").state == "88"

        await poll(hass, freezer)
        assert state_of(hass, "device_tracker", "device_tracker").state == "unavailable"
        assert state_of(hass, "sensor", "battery").state == "unavailable"
        assert state_of(hass, "binary_sensor", "online").state == "unavailable"
        # What comes from the line needs no location report and stays put.
        assert state_of(hass, "sensor", "phone_number").state == "5555550100"
        assert state_of(hass, "sensor", "imei").state == "490154203237518"
        assert state_of(hass, "sensor", "device_type").state == "gabb-watch-3e-silver"
        assert state_of(hass, "sensor", "model").state == "Gabb Watch 3e Silver"

        # It comes straight back when the device reports again.
        get_locations.return_value = locations
        await poll(hass, freezer)
        assert state_of(hass, "sensor", "battery").state == "88"


async def test_miss_counter_resets_when_the_device_reappears(
    hass, freezer, lines, locations
) -> None:
    freezer.move_to(REPORTED + datetime.timedelta(minutes=1))
    entry = make_entry(hass)
    with mock_api(lines, locations) as (_, get_locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        for returned in ([], [], locations, [], []):
            get_locations.return_value = returned
            await poll(hass, freezer)
            assert state_of(hass, "sensor", "battery").state == "88"
    assert entry.runtime_data.data[GABB_ID].missed_polls == 2


async def test_newest_report_wins_when_a_device_has_several(
    hass, freezer, lines, locations
) -> None:
    freezer.move_to(REPORTED + datetime.timedelta(minutes=30))
    newer = dict(locations[0], timestamp="1781259000000", battery_level=71)
    entry = make_entry(hass)
    with mock_api(lines, [newer, locations[0]]):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert state_of(hass, "sensor", "battery").state == "71"


async def test_lines_fetched_at_startup_and_hourly(
    hass, freezer, lines, locations
) -> None:
    """devices/full is read once at startup and again after an hour."""
    freezer.move_to(REPORTED)
    entry = make_entry(hass)
    with mock_api(lines, locations) as (get_lines, get_locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert get_lines.call_count == 1

        for _ in range(11):  # 55 minutes
            await poll(hass, freezer)
        assert get_lines.call_count == 1
        assert get_locations.call_count == 12

        await poll(hass, freezer)  # 60 minutes
        assert get_lines.call_count == 2


async def test_failed_hourly_lines_refresh_keeps_cached_lines(
    hass, freezer, lines, locations
) -> None:
    freezer.move_to(REPORTED)
    entry = make_entry(hass)
    with mock_api(lines, locations) as (get_lines, _):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        get_lines.side_effect = GabbConnectionError("down")
        freezer.tick(datetime.timedelta(hours=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert entry.runtime_data.last_update_success
    assert state_of(hass, "sensor", "battery").state == "88"


async def test_line_removed_from_account_makes_entities_unavailable(
    hass, freezer, lines, locations
) -> None:
    freezer.move_to(REPORTED)
    entry = make_entry(hass)
    with mock_api(lines, locations) as (get_lines, _):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        get_lines.return_value = []
        freezer.tick(datetime.timedelta(hours=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert state_of(hass, "sensor", "battery").state == "unavailable"


async def test_connection_error_at_setup_retries(hass, lines) -> None:
    entry = make_entry(hass)
    with (
        patch(f"{CLIENT}.async_get_lines", AsyncMock(return_value=lines)),
        patch(
            f"{CLIENT}.async_get_locations",
            AsyncMock(side_effect=GabbConnectionError("down")),
        ),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_auth_error_at_setup_starts_reauth(hass) -> None:
    entry = make_entry(hass)
    with patch(f"{CLIENT}.async_get_lines", AsyncMock(side_effect=GabbAuthError)):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


async def test_auth_error_while_running_starts_reauth(
    hass, freezer, lines, locations
) -> None:
    freezer.move_to(REPORTED)
    entry = make_entry(hass)
    with mock_api(lines, locations) as (_, get_locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        get_locations.side_effect = GabbAuthError
        await poll(hass, freezer)
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]


@pytest.mark.parametrize("options", [{"scan_interval": 5}, {"scan_interval": "bad"}])
async def test_scan_interval_is_clamped(hass, lines, locations, options) -> None:
    entry = make_entry(hass, options=options)
    with mock_api(lines, locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    interval = entry.runtime_data.update_interval.total_seconds()
    assert interval == (60 if options["scan_interval"] == 5 else 300)
    assert dt_util.utcnow().tzinfo is not None


async def test_rotated_refresh_token_is_stored_without_a_reload(
    hass, lines, locations
) -> None:
    """The entry keeps the newest refresh token and is not reloaded for it."""
    entry = make_entry(hass)
    with (
        mock_api(lines, locations),
        patch("custom_components.gabb_wireless.GabbApiClient") as client_class,
    ):
        client = client_class.return_value
        client.async_get_lines = AsyncMock(return_value=lines)
        client.async_get_locations = AsyncMock(return_value=locations)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        kwargs = client_class.call_args.kwargs
        assert kwargs["refresh_token"] is None
        coordinator = entry.runtime_data

        kwargs["on_refresh_token"]("rotated-1")
        kwargs["on_refresh_token"]("rotated-1")
        await hass.async_block_till_done()

    assert entry.data == {**ENTRY_DATA, "refresh_token": "rotated-1"}
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data is coordinator
    assert client_class.call_count == 1


async def test_stored_refresh_token_is_given_to_the_client(
    hass, lines, locations
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="parent@example.com",
        data={**ENTRY_DATA, "refresh_token": "kept"},
        version=2,
        minor_version=2,
    )
    entry.add_to_hass(hass)
    with patch("custom_components.gabb_wireless.GabbApiClient") as client_class:
        client = client_class.return_value
        client.async_get_lines = AsyncMock(return_value=lines)
        client.async_get_locations = AsyncMock(return_value=locations)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert client_class.call_args.kwargs["refresh_token"] == "kept"


async def test_options_change_reloads_the_entry(hass, lines, locations) -> None:
    entry = make_entry(hass)
    with mock_api(lines, locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        first = entry.runtime_data
        hass.config_entries.async_update_entry(entry, options={"scan_interval": 120})
        await hass.async_block_till_done()
    assert entry.runtime_data is not first
    assert entry.runtime_data.update_interval.total_seconds() == 120


SECOND_ID = "22222222-2222-4222-8222-222222222222"


def second_line(lines) -> dict:
    return dict(
        lines[0],
        gabb_id=SECOND_ID,
        first_name="Alex",
        username="alex01",
        mdn=5555550101,
        imei=490154203237526,
        productName="Gabb Phone 4",
        sku="gabb-phone-4",
    )


def state_for(hass: HomeAssistant, gabb_id: str, platform: str, key: str):
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{DOMAIN}_{gabb_id}_{key}"
    )
    assert entity_id is not None, f"no {platform} entity for {key}"
    return hass.states.get(entity_id)


async def test_two_lines_make_two_devices(hass, freezer, lines, locations) -> None:
    """Each line gets its own device and its own values."""
    freezer.move_to(REPORTED + datetime.timedelta(minutes=5))
    lines.append(second_line(lines))
    locations.append(
        dict(
            locations[0],
            id="eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
            gabb_id=SECOND_ID,
            latitude=11.0,
            longitude=21.0,
            battery_level=40,
            plugged_in=1,
        )
    )
    entry = make_entry(hass)
    with mock_api(lines, locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    dev_reg = dr.async_get(hass)
    devices = dr.async_entries_for_config_entry(dev_reg, entry.entry_id)
    assert sorted(device.name for device in devices) == ["Alex Example", "Sam Example"]
    assert find_device(dev_reg, entry.entry_id, SECOND_ID).model == "Gabb Phone 4"

    first = state_for(hass, GABB_ID, "device_tracker", "device_tracker")
    second = state_for(hass, SECOND_ID, "device_tracker", "device_tracker")
    assert (first.attributes["latitude"], first.attributes["longitude"]) == (10.0, 20.0)
    assert (second.attributes["latitude"], second.attributes["longitude"]) == (
        11.0,
        21.0,
    )
    assert state_for(hass, GABB_ID, "sensor", "battery").state == "88"
    assert state_for(hass, SECOND_ID, "sensor", "battery").state == "40"
    assert state_for(hass, GABB_ID, "binary_sensor", "charging").state == "off"
    assert state_for(hass, SECOND_ID, "binary_sensor", "charging").state == "on"
    assert state_for(hass, SECOND_ID, "sensor", "phone_number").state == "5555550101"


async def test_line_without_a_location_record(hass, freezer, lines, locations) -> None:
    """A line get-all never mentions keeps the entities that need no location."""
    freezer.move_to(REPORTED + datetime.timedelta(minutes=5))
    lines.append(second_line(lines))
    entry = make_entry(hass)
    with mock_api(lines, locations):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        # Nothing to show yet, but nothing is unavailable either.
        assert state_for(hass, SECOND_ID, "sensor", "battery").state == "unknown"
        assert state_for(hass, SECOND_ID, "binary_sensor", "online").state == "unknown"
        assert state_for(hass, SECOND_ID, "sensor", "model").state == "Gabb Phone 4"

        await poll(hass, freezer)
        await poll(hass, freezer)  # third response without this device

    for platform, key in (
        ("device_tracker", "device_tracker"),
        ("sensor", "battery"),
        ("sensor", "gps_date"),
        ("sensor", "speed"),
        ("binary_sensor", "online"),
        ("binary_sensor", "charging"),
    ):
        assert state_for(hass, SECOND_ID, platform, key).state == "unavailable"
    assert state_for(hass, SECOND_ID, "sensor", "phone_number").state == "5555550101"
    assert state_for(hass, SECOND_ID, "sensor", "imei").state == "490154203237526"
    assert state_for(hass, SECOND_ID, "sensor", "device_type").state == "gabb-phone-4"
    assert state_for(hass, SECOND_ID, "sensor", "model").state == "Gabb Phone 4"
    # The device that does report is untouched.
    assert state_for(hass, GABB_ID, "sensor", "battery").state == "88"


async def test_real_client_recovers_or_asks_for_reauth(
    hass, freezer, lines, locations
) -> None:
    """The real client behind the coordinator, fed by a fake HTTP session.

    Covers the whole chain: a rejected access token, a rejected refresh
    token, a new sign-in, a block that is not about credentials, and at last
    a password that Gabb turns down.
    """
    from custom_components.gabb_wireless.api import (
        LINES_URL,
        LOCATIONS_URL,
        LOGIN_URL,
        REFRESH_URL,
    )

    from .test_api import FakeSession

    freezer.move_to(REPORTED + datetime.timedelta(minutes=1))
    session = FakeSession()
    session.add(LOGIN_URL, body=token_response(3600, "refresh-1"))
    session.add(LINES_URL, body={"lines": lines})
    session.add(LOCATIONS_URL, body=locations)

    entry = make_entry(hass)
    with patch(
        "custom_components.gabb_wireless.async_get_clientsession", return_value=session
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert session.urls() == [LOGIN_URL, LINES_URL, LOCATIONS_URL]
        assert entry.data["refresh_token"] == "refresh-1"
        assert state_of(hass, "sensor", "battery").state == "88"

        # Access token and refresh token both rejected: a new sign-in fixes it.
        session.calls.clear()
        session.add(LOCATIONS_URL, status=401)
        session.add(REFRESH_URL, status=401)
        session.add(LOGIN_URL, body=token_response(3600, "refresh-2"))
        session.add(LOCATIONS_URL, body=[dict(locations[0], battery_level=77)])
        await poll(hass, freezer)
        assert session.urls() == [LOCATIONS_URL, REFRESH_URL, LOGIN_URL, LOCATIONS_URL]
        assert state_of(hass, "sensor", "battery").state == "77"
        assert entry.data["refresh_token"] == "refresh-2"
        assert entry.state is ConfigEntryState.LOADED

        # A 403 is a failed poll and nothing more: no renewal, no reauth.
        session.calls.clear()
        session.add(LOCATIONS_URL, status=403)
        await poll(hass, freezer)
        assert session.urls() == [LOCATIONS_URL]
        assert not entry.runtime_data.last_update_success
        assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)

        # The next poll works again.
        session.calls.clear()
        session.add(LOCATIONS_URL, body=locations)
        await poll(hass, freezer)
        assert entry.runtime_data.last_update_success

        # The password no longer works: refresh fails, sign-in is turned down.
        session.calls.clear()
        session.add(LOCATIONS_URL, status=401)
        session.add(REFRESH_URL, status=401)
        session.add(LOGIN_URL, status=422, body={"result": "Invalid username or password"})
        await poll(hass, freezer)
        assert session.urls() == [LOCATIONS_URL, REFRESH_URL, LOGIN_URL]

    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]
    # The session saw the password only in sign-in requests.
    for call in session.calls:
        if call["url"] != LOGIN_URL:
            assert "hunter2" not in json.dumps(call["json"] or {})
