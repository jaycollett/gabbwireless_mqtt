"""Base entity for the Gabb Wireless integration."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import GabbDataUpdateCoordinator
from .models import GabbDevice


class GabbEntity(CoordinatorEntity[GabbDataUpdateCoordinator]):
    """Common base for all Gabb Wireless entities."""

    _attr_has_entity_name = True
    # Entities fed by the location report go unavailable when the device stops
    # reporting. Entities fed by the line alone set this to False.
    _requires_location = True

    def __init__(
        self, coordinator: GabbDataUpdateCoordinator, gabb_id: str, key: str
    ) -> None:
        """Initialize the entity for one device, identified by its gabb_id."""
        super().__init__(coordinator)
        self._gabb_id = gabb_id
        self._attr_unique_id = f"{DOMAIN}_{gabb_id}_{key}"
        device = coordinator.data.get(gabb_id) if coordinator.data else None
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, gabb_id)},
            name=device.name if device else "Gabb device",
            manufacturer="Gabb Wireless",
            model=device.model if device else None,
            model_id=device.sku if device else None,
        )

    @property
    def device(self) -> GabbDevice | None:
        """Return this entity's device from coordinator data, if present."""
        if not self.coordinator.data:
            return None
        return self.coordinator.data.get(self._gabb_id)

    @property
    def available(self) -> bool:
        """Unavailable when the line is gone or the device stopped reporting."""
        device = self.device
        if not super().available or device is None:
            return False
        return device.available or not self._requires_location
