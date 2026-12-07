"""Device tracker platform for the Gabb Wireless integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import GabbConfigEntry, GabbDataUpdateCoordinator
from .entity import GabbEntity

# Non-identifying report details worth having as attributes.
ATTRIBUTE_KEYS = ("source", "location_technology")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GabbConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Gabb device trackers from a config entry."""
    coordinator = entry.runtime_data
    known_ids: set[str] = set()

    @callback
    def _async_add_new_devices() -> None:
        new_ids = set(coordinator.data or {}) - known_ids
        if new_ids:
            known_ids.update(new_ids)
            async_add_entities(
                GabbDeviceTracker(coordinator, gabb_id) for gabb_id in sorted(new_ids)
            )

    _async_add_new_devices()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_devices))


class GabbDeviceTracker(GabbEntity, TrackerEntity):
    """GPS tracker for a single Gabb device."""

    _attr_name = None
    _attr_source_type = SourceType.GPS

    def __init__(self, coordinator: GabbDataUpdateCoordinator, gabb_id: str) -> None:
        """Initialize the tracker."""
        super().__init__(coordinator, gabb_id, "device_tracker")

    @property
    def latitude(self) -> float | None:
        """Return the device latitude."""
        device = self.device
        return device.latitude if device else None

    @property
    def longitude(self) -> float | None:
        """Return the device longitude."""
        device = self.device
        return device.longitude if device else None

    @property
    def battery_level(self) -> int | None:
        """Return the device battery level."""
        device = self.device
        return device.battery_level if device else None

    @property
    def location_accuracy(self) -> float:
        """Return the reported accuracy of the fix in meters, 0 if unknown."""
        device = self.device
        accuracy = device.accuracy if device else None
        return accuracy if accuracy is not None else 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose how the location was obtained."""
        device = self.device
        if device is None or device.location is None:
            return {}
        return {
            key: device.location[key]
            for key in ATTRIBUTE_KEYS
            if isinstance(device.location.get(key), str)
        }
