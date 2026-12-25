"""Scene select for the Luke Roberts integration."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import LukeRobertsConfigEntry, LukeRobertsCoordinator
from .entity import LukeRobertsEntity, scene_id_from_label

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LukeRobertsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the scene select."""
    async_add_entities([LukeRobertsSceneSelect(entry.runtime_data)])


class LukeRobertsSceneSelect(LukeRobertsEntity, SelectEntity):
    """Select the active scene, including the Off scene."""

    _attr_translation_key = "scene"

    def __init__(self, coordinator: LukeRobertsCoordinator) -> None:
        super().__init__(coordinator, "scene")

    @property
    def options(self) -> list[str]:
        return list(self.coordinator.data.scene_labels.values())

    @property
    def current_option(self) -> str | None:
        data = self.coordinator.data
        return data.scene_labels.get(data.lamp.current_scene_id)

    async def async_select_option(self, option: str) -> None:
        """Select a scene."""
        await self.coordinator.async_select_scene(
            scene_id_from_label(self.coordinator.data.scene_labels, option)
        )
