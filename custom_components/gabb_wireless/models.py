"""Data model for a Gabb device, joined from the two cloud services."""

from __future__ import annotations

import datetime
import math
from dataclasses import dataclass, field
from typing import Any

from .const import ONLINE_MAX_AGE

UTC = datetime.timezone.utc


def _number(value: Any) -> float | None:
    """Return a finite number, or None for anything else (including bools).

    The API sends some numbers as strings (``timestamp`` for one), so numeric
    strings are accepted for every numeric field.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _text(value: Any) -> str | None:
    """Return a non-empty string form of the value, or None."""
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    return text or None


def _flag(value: Any) -> bool | None:
    """Read the API's 0/1 flags, also when they arrive as strings."""
    if isinstance(value, bool):
        return value
    number = _number(value)
    return None if number is None else number != 0


def parse_report_time(location: dict[str, Any]) -> datetime.datetime | None:
    """Return when a location report was made, as an aware UTC datetime.

    ``timestamp`` is epoch milliseconds (sent as a string). ``updated_at`` and
    ``created_at`` are ISO 8601 and are used when it is missing.
    """
    raw = location.get("timestamp")
    try:
        millis = float(raw)
    except (TypeError, ValueError):
        millis = None
    if millis is not None and millis > 0:
        try:
            return datetime.datetime.fromtimestamp(millis / 1000, UTC)
        except (OverflowError, OSError, ValueError):
            pass
    for key in ("updated_at", "created_at"):
        value = location.get(key)
        if not isinstance(value, str) or not value:
            continue
        try:
            parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
    return None


@dataclass
class GabbDevice:
    """One child device: its line on the account plus its last location report."""

    gabb_id: str
    # Raw API records. Kept out of the repr: they hold names, numbers and
    # coordinates, and a repr can end up in a log line.
    line: dict[str, Any] = field(repr=False)
    location: dict[str, Any] | None = field(default=None, repr=False)
    # Consecutive location responses this device was missing from.
    missed_polls: int = 0
    # False once the device has been missing from too many location responses
    # in a row. Only what comes from the location report depends on this; what
    # comes from the line (model, phone number) stays available.
    available: bool = True
    _report_time: datetime.datetime | None = field(default=None, repr=False)

    def set_location(self, location: dict[str, Any]) -> None:
        """Store a fresh location report."""
        self.location = location
        self._report_time = parse_report_time(location)

    def _location_value(self, key: str) -> Any:
        return self.location.get(key) if self.location else None

    @property
    def name(self) -> str:
        """Display name: the child's name, then username, then a fallback."""
        parts = [_text(self.line.get("first_name")), _text(self.line.get("last_name"))]
        full = " ".join(part for part in parts if part)
        return full or _text(self.line.get("username")) or "Gabb device"

    @property
    def model(self) -> str | None:
        return _text(self.line.get("productName"))

    @property
    def sku(self) -> str | None:
        return _text(self.line.get("sku"))

    @property
    def phone_number(self) -> str | None:
        return _text(self.line.get("mdn"))

    @property
    def imei(self) -> str | None:
        return _text(self.line.get("imei")) or _text(self._location_value("imei"))

    @property
    def latitude(self) -> float | None:
        return _number(self._location_value("latitude"))

    @property
    def longitude(self) -> float | None:
        return _number(self._location_value("longitude"))

    @property
    def accuracy(self) -> float | None:
        value = _number(self._location_value("accuracy"))
        return value if value is not None and value > 0 else None

    @property
    def altitude(self) -> float | None:
        return _number(self._location_value("altitude"))

    @property
    def speed(self) -> float | None:
        return _number(self._location_value("speed"))

    @property
    def signal_strength(self) -> float | None:
        return _number(self._location_value("signal_strength"))

    @property
    def battery_level(self) -> int | None:
        value = _number(self._location_value("battery_level"))
        return int(value) if value is not None else None

    @property
    def charging(self) -> bool | None:
        return _flag(self._location_value("plugged_in"))

    @property
    def shutdown(self) -> bool | None:
        return _flag(self._location_value("shutdown"))

    @property
    def report_time(self) -> datetime.datetime | None:
        """When the device made its last location report (aware, UTC)."""
        return self._report_time

    def is_online(self, now: datetime.datetime) -> bool | None:
        """Online means not shut down and a recent enough location report.

        The age is measured from the report's own timestamp, never from when
        it was fetched. Returns None when there is no report to judge by.
        """
        if self.location is None or self._report_time is None:
            return None
        if self.shutdown:
            return False
        return now - self._report_time < ONLINE_MAX_AGE
