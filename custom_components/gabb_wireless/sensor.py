"""Sensor platform for the Gabb Wireless integration."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfLength, UnitOfSpeed
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.typing import StateType

from .coordinator import GabbConfigEntry, GabbDataUpdateCoordinator
from .entity import GabbEntity
from .models import GabbDevice


@dataclass(frozen=True, kw_only=True)
class GabbSensorEntityDescription(SensorEntityDescription):
    """Describes a Gabb Wireless sensor."""

    value_fn: Callable[[GabbDevice], StateType | datetime.datetime]
    # False for values read from the line, which need no location report.
    requires_location: bool = True


SENSOR_DESCRIPTIONS: tuple[GabbSensorEntityDescription, ...] = (
    GabbSensorEntityDescription(
        key="battery",
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda device: device.battery_level,
    ),
    GabbSensorEntityDescription(
        key="gps_date",
        translation_key="gps_date",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda device: device.report_time,
    ),
    GabbSensorEntityDescription(
        key="speed",
        device_class=SensorDeviceClass.SPEED,
        native_unit_of_measurement=UnitOfSpeed.METERS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda device: device.speed,
    ),
    GabbSensorEntityDescription(
        key="altitude",
        translation_key="altitude",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.METERS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        entity_registry_enabled_default=False,
        value_fn=lambda device: device.altitude,
    ),
    GabbSensorEntityDescription(
        key="signal_strength",
        translation_key="signal_strength",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda device: device.signal_strength,
    ),
    GabbSensorEntityDescription(
        key="phone_number",
        translation_key="phone_number",
        entity_category=EntityCategory.DIAGNOSTIC,
        requires_location=False,
        value_fn=lambda device: device.phone_number,
    ),
    GabbSensorEntityDescription(
        key="imei",
        translation_key="imei",
        entity_category=EntityCategory.DIAGNOSTIC,
        requires_location=False,
        value_fn=lambda device: device.imei,
    ),
    GabbSensorEntityDescription(
        key="device_type",
        translation_key="device_type",
        entity_category=EntityCategory.DIAGNOSTIC,
        requires_location=False,
        value_fn=lambda device: device.sku,
    ),
    GabbSensorEntityDescription(
        key="model",
        translation_key="model",
        entity_category=EntityCategory.DIAGNOSTIC,
        requires_location=False,
        value_fn=lambda device: device.model,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GabbConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Gabb sensors from a config entry."""
    coordinator = entry.runtime_data
    known_ids: set[str] = set()

    @callback
    def _async_add_new_devices() -> None:
        new_ids = set(coordinator.data or {}) - known_ids
        if new_ids:
            known_ids.update(new_ids)
            async_add_entities(
                GabbSensor(coordinator, gabb_id, description)
                for gabb_id in sorted(new_ids)
                for description in SENSOR_DESCRIPTIONS
            )

    _async_add_new_devices()
    entry.async_on_unload(coordinator.async_add_listener(_async_add_new_devices))


class GabbSensor(GabbEntity, SensorEntity):
    """A sensor backed by one property of a Gabb device."""

    entity_description: GabbSensorEntityDescription

    def __init__(
        self,
        coordinator: GabbDataUpdateCoordinator,
        gabb_id: str,
        description: GabbSensorEntityDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, gabb_id, description.key)
        self.entity_description = description
        self._requires_location = description.requires_location

    @property
    def native_value(self) -> StateType | datetime.datetime:
        """Return the sensor value from coordinator data."""
        device = self.device
        if device is None:
            return None
        return self.entity_description.value_fn(device)
