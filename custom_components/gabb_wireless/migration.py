"""Clean up registry entries left by the 0.4.x releases.

Those releases talked to the older FiLIP service and keyed every device and
entity on its numeric FiLIP device id. Entries are now keyed on the gabb_id
(a UUID). Old entries must never sit next to new ones, so before any entity is
created each old device is either rekeyed onto its gabb_id (keeping entity ids,
customisations and history) or removed.

Which old device corresponds to which gabb_id is decided in one place:
``match_legacy_devices``.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN
from .models import GabbDevice

_LOGGER = logging.getLogger(__name__)

# Entity keys of the 0.4.x releases, longest first so suffix matching is exact.
_LEGACY_KEYS = (
    "firmware_version",
    "device_tracker",
    "phone_number",
    "device_type",
    "gps_date",
    "battery",
    "online",
    "model",
    "imei",
)
ISSUE_PERSON_TRACKER_REMOVED = "person_tracker_removed"

# Keys that no longer have an entity; these are removed even on a match.
_RETIRED_KEYS = frozenset({"firmware_version"})


@dataclass(frozen=True)
class LegacyDevice:
    """A device registered by a 0.4.x release."""

    legacy_id: str
    name: str | None


def find_device(
    dev_reg: dr.DeviceRegistry, entry_id: str, identifier: str
) -> dr.DeviceEntry | None:
    """Return this config entry's device with the given identifier.

    A scan of the entry's devices, because the registry's own lookup by
    identifier changed name between Home Assistant releases.
    """
    for device in dr.async_entries_for_config_entry(dev_reg, entry_id):
        if (DOMAIN, identifier) in device.identifiers:
            return device
    return None


def _is_gabb_id(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def _split_unique_id(unique_id: str) -> tuple[str, str] | None:
    """Split ``gabb_wireless_<device id>_<key>`` into ``(device id, key)``."""
    prefix = f"{DOMAIN}_"
    if not unique_id.startswith(prefix):
        return None
    rest = unique_id[len(prefix) :]
    for key in _LEGACY_KEYS:
        suffix = f"_{key}"
        if rest.endswith(suffix) and len(rest) > len(suffix):
            return rest[: -len(suffix)], key
    return None


def match_legacy_devices(
    legacy_devices: list[LegacyDevice], devices: dict[str, GabbDevice]
) -> dict[str, str]:
    """Map old FiLIP device ids to gabb_ids.

    The only accepted evidence is a line whose ``smartcom_device_id`` equals
    the old FiLIP device id exactly. Names and "one old device, one new
    device" are guesses and are not used. Lines that Gabb has already moved
    off FiLIP report ``smartcom_device_id: null`` and so never match.

    Devices left out of the result are removed rather than rekeyed.
    """
    by_smartcom_id: dict[str, str] = {}
    for gabb_id, device in devices.items():
        smartcom_id = device.line.get("smartcom_device_id")
        if smartcom_id is None or isinstance(smartcom_id, bool):
            continue
        smartcom_id = str(smartcom_id).strip()
        if smartcom_id:
            by_smartcom_id.setdefault(smartcom_id, gabb_id)
    return {
        legacy.legacy_id: by_smartcom_id[legacy.legacy_id]
        for legacy in legacy_devices
        if legacy.legacy_id in by_smartcom_id
    }


@callback
def async_migrate_legacy_registry(
    hass: HomeAssistant, entry: ConfigEntry, devices: dict[str, GabbDevice]
) -> None:
    """Rekey or remove every 0.4.x registry entry of this config entry.

    Runs once per config entry, after the first successful poll (see
    ``async_setup_entry``). Running it again is harmless: once no old entries
    are left it does nothing.
    """
    ent_reg = er.async_get(hass)
    dev_reg = dr.async_get(hass)

    legacy_entities: list[tuple[er.RegistryEntry, str, str]] = []
    for entity in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        parts = _split_unique_id(entity.unique_id)
        if parts is not None and not _is_gabb_id(parts[0]):
            legacy_entities.append((entity, parts[0], parts[1]))

    legacy_devices: dict[str, dr.DeviceEntry] = {}
    for device in dr.async_entries_for_config_entry(dev_reg, entry.entry_id):
        for domain, identifier in device.identifiers:
            if domain == DOMAIN and not _is_gabb_id(identifier):
                legacy_devices[identifier] = device

    if not legacy_entities and not legacy_devices:
        return

    legacy_ids = set(legacy_devices) | {legacy_id for _, legacy_id, _ in legacy_entities}
    candidates = [
        LegacyDevice(
            legacy_id=legacy_id,
            name=(
                (legacy_devices[legacy_id].name_by_user or legacy_devices[legacy_id].name)
                if legacy_id in legacy_devices
                else None
            ),
        )
        for legacy_id in sorted(legacy_ids)
    ]
    mapping: dict[str, str] = {}
    for legacy_id, gabb_id in match_legacy_devices(candidates, devices).items():
        # Trust only matches onto a known device, and only one per device.
        if legacy_id in legacy_ids and gabb_id in devices:
            if gabb_id not in mapping.values():
                mapping[legacy_id] = gabb_id

    rekeyed = removed = 0
    removed_trackers: list[str] = []
    for entity, legacy_id, key in legacy_entities:
        gabb_id = mapping.get(legacy_id)
        new_unique_id = f"{DOMAIN}_{gabb_id}_{key}"
        if (
            gabb_id is None
            or key in _RETIRED_KEYS
            or ent_reg.async_get_entity_id(entity.domain, DOMAIN, new_unique_id)
        ):
            ent_reg.async_remove(entity.entity_id)
            removed += 1
            if entity.domain == "device_tracker":
                removed_trackers.append(entity.entity_id)
        else:
            ent_reg.async_update_entity(entity.entity_id, new_unique_id=new_unique_id)
            rekeyed += 1

    for legacy_id, device in legacy_devices.items():
        gabb_id = mapping.get(legacy_id)
        if gabb_id is None or find_device(dev_reg, entry.entry_id, gabb_id):
            dev_reg.async_remove_device(device.id)
        else:
            dev_reg.async_update_device(
                device.id, new_identifiers={(DOMAIN, gabb_id)}
            )

    if removed_trackers:
        # Removing a tracker's registry entry makes Home Assistant drop it
        # from every person it was assigned to, even though the new tracker
        # takes the same entity id. Only the user can put it back.
        ir.async_create_issue(
            hass,
            DOMAIN,
            f"{ISSUE_PERSON_TRACKER_REMOVED}_{entry.entry_id}",
            is_fixable=False,
            is_persistent=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_PERSON_TRACKER_REMOVED,
            translation_placeholders={
                "trackers": ", ".join(sorted(removed_trackers))
            },
        )

    # The old FiLIP ids only: no gabb_ids, names, IMEIs or phone numbers.
    for legacy_id in sorted(legacy_ids):
        if legacy_id in mapping:
            _LOGGER.info(
                "0.4.x device %s matched a device on the Gabb cloud; its "
                "entities were kept",
                legacy_id,
            )
        else:
            _LOGGER.info(
                "0.4.x device %s has no match on the Gabb cloud; its entities "
                "were removed and will be created again",
                legacy_id,
            )
    _LOGGER.info(
        "Migrated Gabb Wireless entries from the 0.4.x releases: "
        "%s entities kept, %s removed",
        rekeyed,
        removed,
    )
