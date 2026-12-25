"""Base entity for the Luke Roberts integration."""

from __future__ import annotations

from homeassistant.components import bluetooth
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import LukeRobertsCoordinator


def scene_id_from_label(labels: dict[int, str], label: str) -> int:
    """Id of the scene shown under this label."""
    for scene_id, scene_label in labels.items():
        if scene_label == label:
            return scene_id
    raise ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="unknown_effect",
        translation_placeholders={"effect": label},
    )


class LukeRobertsEntity(CoordinatorEntity[LukeRobertsCoordinator]):
    """Common device info and availability."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: LukeRobertsCoordinator, key: str | None) -> None:
        super().__init__(coordinator)
        lamp = coordinator.lamp
        mac = dr.format_mac(lamp.address)
        self._attr_unique_id = mac if key is None else f"{mac}-{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, mac)},
            connections={(dr.CONNECTION_BLUETOOTH, lamp.address)},
            name=lamp.name,
            manufacturer="Luke Roberts",
            model="Luvo",
        )

    @property
    def available(self) -> bool:
        return super().available and bluetooth.async_address_present(
            self.hass, self.coordinator.lamp.address, connectable=True
        )
