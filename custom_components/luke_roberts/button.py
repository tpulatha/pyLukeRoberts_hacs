"""Scene step buttons for the Luke Roberts integration."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import LukeRobertsConfigEntry, LukeRobertsCoordinator
from .entity import LukeRobertsEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LukeRobertsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the scene step buttons."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            LukeRobertsSceneStepButton(coordinator, "next_scene", 1),
            LukeRobertsSceneStepButton(coordinator, "previous_scene", -1),
        ]
    )


class LukeRobertsSceneStepButton(LukeRobertsEntity, ButtonEntity):
    """Step through the scenes in the order of the app, stopping at both ends."""

    def __init__(
        self, coordinator: LukeRobertsCoordinator, key: str, direction: int
    ) -> None:
        super().__init__(coordinator, key)
        self._attr_translation_key = key
        self._direction = direction

    async def async_press(self) -> None:
        """Select the neighboring scene."""
        await self.coordinator.async_step_scene(self._direction)
