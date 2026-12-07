"""Tests for the device model: field mapping, report time, online state."""

from __future__ import annotations

import datetime

import pytest

from custom_components.gabb_wireless.models import GabbDevice, parse_report_time

from .conftest import GABB_ID

UTC = datetime.timezone.utc
REPORTED = datetime.datetime(2026, 6, 12, 10, 0, tzinfo=UTC)


def _device(lines, locations) -> GabbDevice:
    device = GabbDevice(gabb_id=GABB_ID, line=lines[0])
    device.set_location(locations[0])
    return device


def test_field_mapping(lines, locations) -> None:
    device = _device(lines, locations)
    assert device.name == "Sam Example"
    assert device.model == "Gabb Watch 3e Silver"
    assert device.sku == "gabb-watch-3e-silver"
    assert device.phone_number == "5555550100"
    assert device.imei == "490154203237518"
    assert device.latitude == 35.1234
    assert device.longitude == -80.5678
    assert device.accuracy == 12.817
    assert device.altitude == 210
    assert device.speed == 0
    assert device.signal_strength is None
    assert device.battery_level == 88
    assert device.charging is False
    assert device.shutdown is False
    assert device.report_time == REPORTED


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ({"first_name": "Sam", "last_name": None}, "Sam"),
        ({"first_name": " ", "last_name": "", "username": "sam01"}, "sam01"),
        ({}, "Gabb device"),
    ],
)
def test_name_fallbacks(line, expected) -> None:
    assert GabbDevice(gabb_id=GABB_ID, line=line).name == expected


def test_imei_falls_back_to_location_record(locations) -> None:
    device = GabbDevice(gabb_id=GABB_ID, line={})
    device.set_location(locations[0])
    assert device.imei == "490154203237518"


@pytest.mark.parametrize(
    ("record", "expected"),
    [
        ({"timestamp": "1781258400000"}, REPORTED),
        ({"timestamp": 1781258400000}, REPORTED),
        ({"timestamp": None, "updated_at": "2026-06-12T10:00:00.000000Z"}, REPORTED),
        ({"timestamp": "junk", "created_at": "2026-06-12T06:00:00-04:00"}, REPORTED),
        ({"updated_at": "2026-06-12T10:00:00"}, REPORTED),
        ({"timestamp": "", "updated_at": "nope"}, None),
        ({}, None),
    ],
)
def test_parse_report_time(record, expected) -> None:
    parsed = parse_report_time(record)
    assert parsed == expected
    if parsed is not None:
        assert parsed.utcoffset() == datetime.timedelta(0)


@pytest.mark.parametrize(
    ("age_minutes", "shutdown", "expected"),
    [
        (0, 0, True),
        (44, 0, True),
        (45, 0, False),
        (600, 0, False),
        (1, 1, False),
        (1, None, True),
    ],
)
def test_is_online(lines, locations, age_minutes, shutdown, expected) -> None:
    """Online needs a report newer than 45 minutes and no shutdown flag."""
    locations[0]["shutdown"] = shutdown
    device = _device(lines, locations)
    now = REPORTED + datetime.timedelta(minutes=age_minutes)
    assert device.is_online(now) is expected


def test_is_online_unknown_without_a_report(lines, locations) -> None:
    device = GabbDevice(gabb_id=GABB_ID, line=lines[0])
    assert device.is_online(REPORTED) is None
    locations[0].update(timestamp=None, updated_at=None, created_at=None)
    device.set_location(locations[0])
    assert device.is_online(REPORTED) is None


def test_non_numeric_values_are_ignored(lines, locations) -> None:
    locations[0].update(
        latitude="35.1", battery_level=True, accuracy=0, plugged_in="yes"
    )
    device = _device(lines, locations)
    assert device.latitude is None
    assert device.battery_level is None
    assert device.accuracy is None
    assert device.charging is None
