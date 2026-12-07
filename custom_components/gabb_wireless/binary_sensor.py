"""Binary sensor platform for the Gabb Wireless integration."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import GabbConfigEntry, GabbDataUpdateCoordinator
from .entity import GabbEntity
from .models import GabbDevice


@dataclass(frozen=True, kw_only=True)
class GabbBinarySensorEntityDescription(BinarySensorEntityDescription):
    """Describes a Gabb Wireless binary sensor."""

    value_fn: Callable[[GabbDevice, datetime.datetime], bool | None]


BINARY_SENSOR_DESCRIPTIONS: tuple[GabbBinarySensorEntityDescription, ...] = (
    GabbBinarySensorEntityDescription(
        key="online",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda device, now: device.is_online(now),
    ),
    GabbBinarySensorEntityDescription(
        key="charging",
        device_class=BinarySensorDeviceClass.BATTERY_CHARGING,
        value_fn=lambda device, now: device.charging,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GabbConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Gabb binary sensors from a config entry."""
    coordinator = entry.runtime_data
    known_ids: set[str] = set()

    @callback
    def _async_add_new_devices() -> None:
        new_ids = set(coordinator.data or {}) - known_ids
        if new_ids:
            known_ids.update(new_ids)
            async_add_entities(
                GabbBinarySensor(coordinator, gabb_id, description)
                for gabb_id in sorted(new_ids)
                for description in BINARY_SENSOR_DESCRIPTIONS
            )

    _async_add_new_devices()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_devices))


class GabbBinarySensor(GabbEntity, BinarySensorEntity):
    """A binary sensor backed by one property of a Gabb device."""

    entity_description: GabbBinarySensorEntityDescription

    def __init__(
        self,
        coordinator: GabbDataUpdateCoordinator,
        gabb_id: str,
        description: GabbBinarySensorEntityDescription,
    ) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator, gabb_id, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        """Return the sensor state, evaluated at the time of each update."""
        device = self.device
        if device is None:
            return None
        return self.entity_description.value_fn(device, dt_util.utcnow())
