"""Light platform for the Luke Roberts integration."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from homeassistant.components.light import (
    ColorMode,
    LightEntity,
    LightEntityFeature,
    LightServiceArgument,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from pylukeroberts.const import MAX_KELVIN, MIN_KELVIN, SCENE_OFF

from .const import DOMAIN
from .coordinator import (
    LukeRobertsConfigEntry,
    LukeRobertsCoordinator,
    PartState,
    saturation_to_byte,
)
from .entity import LukeRobertsEntity

# One BLE lamp, one conversation at a time.
PARALLEL_UPDATES = 1

# For a part whose values are unknown, because the active scene defines them.
DEFAULT_PART = PartState(is_on=False, brightness=255, kelvin=3000)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LukeRobertsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Luke Roberts lights from a config entry."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            LukeRobertsLight(coordinator),
            LukeRobertsUplight(coordinator),
            LukeRobertsDownlight(coordinator),
        ]
    )


def brightness_to_percent(brightness: int) -> int:
    """HA brightness 1..255 to 1..100 %, never rounding a lit lamp to 0 %."""
    return max(1, round(brightness * 100 / 255))


def percent_to_brightness(percent: int) -> int:
    """Percent reported by the lamp to HA brightness 1..255.

    The library sends 99 % for 100 %, so both are full brightness.
    """
    return 255 if percent >= 99 else max(1, round(percent * 255 / 100))


def clamp_kelvin(kelvin: int) -> int:
    return min(max(int(kelvin), MIN_KELVIN), MAX_KELVIN)


class LukeRobertsLight(LukeRobertsEntity, LightEntity):
    """The lamp as a whole: scene, brightness and color temperature."""

    _attr_name = None
    _attr_color_mode = ColorMode.COLOR_TEMP
    _attr_supported_color_modes = {ColorMode.COLOR_TEMP}
    _attr_supported_features = LightEntityFeature.EFFECT
    _attr_min_color_temp_kelvin = MIN_KELVIN
    _attr_max_color_temp_kelvin = MAX_KELVIN

    def __init__(self, coordinator: LukeRobertsCoordinator) -> None:
        super().__init__(coordinator, None)

    @property
    def is_on(self) -> bool:
        return self.coordinator.data.lamp.is_on

    @property
    def brightness(self) -> int:
        # Home Assistant counts an unknown brightness as 0, so that dimming by a
        # step would switch the lamp off.
        percent = self.coordinator.data.lamp.brightness
        return 255 if percent is None else percent_to_brightness(percent)

    @property
    def color_temp_kelvin(self) -> int | None:
        return self.coordinator.data.lamp.kelvin

    @property
    def effect(self) -> str | None:
        lamp = self.coordinator.data.lamp
        # The scene stays Off while only the uplight or downlight is lit.
        return None if lamp.current_scene_id == SCENE_OFF else lamp.current_scene_name

    @property
    def effect_list(self) -> list[str]:
        return [
            scene.name
            for scene in self.coordinator.data.lamp.scenes
            if scene.id != SCENE_OFF
        ]

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the lamp on, optionally selecting a scene or adjusting it."""
        scene_id: int | None = None
        if (effect := kwargs.get(LightServiceArgument.EFFECT)) is not None:
            scene_id = next(
                (
                    scene.id
                    for scene in self.coordinator.data.lamp.scenes
                    if scene.name == effect and scene.id != SCENE_OFF
                ),
                None,
            )
            if scene_id is None:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="unknown_effect",
                    translation_placeholders={"effect": str(effect)},
                )
        kelvin = kwargs.get(LightServiceArgument.COLOR_TEMP_KELVIN)
        brightness = kwargs.get(LightServiceArgument.BRIGHTNESS)
        await self.coordinator.async_turn_on(
            scene_id,
            brightness=None
            if brightness is None
            else brightness_to_percent(brightness),
            kelvin=None if kelvin is None else clamp_kelvin(kelvin),
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the lamp off."""
        await self.coordinator.async_turn_off()


class LukeRobertsPartLight(LukeRobertsEntity, LightEntity):
    """Base for the two parts of the lamp.

    The lamp reverts their changes on a scene change or power-down and cannot
    report them back, so the state is assumed. It is unknown while the active
    scene defines it.
    """

    _attr_assumed_state = True
    _attr_min_color_temp_kelvin = MIN_KELVIN
    _attr_max_color_temp_kelvin = MAX_KELVIN

    def __init__(self, coordinator: LukeRobertsCoordinator, key: str) -> None:
        super().__init__(coordinator, key)
        self._attr_translation_key = key

    @property
    def _part(self) -> PartState | None:
        raise NotImplementedError

    async def _async_set_part(self, part: PartState) -> None:
        raise NotImplementedError

    @property
    def is_on(self) -> bool | None:
        if (part := self._part) is not None:
            return part.is_on
        return None if self.coordinator.data.lamp.is_on else False

    @property
    def brightness(self) -> int | None:
        return None if (part := self._part) is None else part.brightness

    @property
    def color_temp_kelvin(self) -> int | None:
        return None if (part := self._part) is None else part.kelvin

    @property
    def hs_color(self) -> tuple[float, float] | None:
        return None if (part := self._part) is None else part.hs_color

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the part on; what is not requested keeps its last value."""
        part = replace(self._part or DEFAULT_PART, is_on=True)
        if (brightness := kwargs.get(LightServiceArgument.BRIGHTNESS)) is not None:
            part = replace(part, brightness=brightness)
        if (kelvin := kwargs.get(LightServiceArgument.COLOR_TEMP_KELVIN)) is not None:
            part = replace(part, kelvin=clamp_kelvin(kelvin), hs_color=None)
        if (hs_color := kwargs.get(LightServiceArgument.HS_COLOR)) is not None:
            if saturation_to_byte(hs_color[1]) == 0:
                # The lamp has no color without saturation: this is white.
                part = replace(
                    part, kelvin=part.kelvin or DEFAULT_PART.kelvin, hs_color=None
                )
            else:
                part = replace(part, kelvin=None, hs_color=hs_color)
        await self._async_set_part(part)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the part off, keeping its values for the next turn-on."""
        await self._async_set_part(replace(self._part or DEFAULT_PART, is_on=False))


class LukeRobertsUplight(LukeRobertsPartLight):
    """The indirect uplight: brightness, and a color or a color temperature."""

    _attr_supported_color_modes = {ColorMode.HS, ColorMode.COLOR_TEMP}

    def __init__(self, coordinator: LukeRobertsCoordinator) -> None:
        super().__init__(coordinator, "uplight")

    @property
    def color_mode(self) -> ColorMode:
        return ColorMode.COLOR_TEMP if self.hs_color is None else ColorMode.HS

    @property
    def _part(self) -> PartState | None:
        return self.coordinator.data.uplight

    async def _async_set_part(self, part: PartState) -> None:
        await self.coordinator.async_set_uplight(part)


class LukeRobertsDownlight(LukeRobertsPartLight):
    """The direct downlight, with its own brightness and color temperature."""

    _attr_supported_color_modes = {ColorMode.COLOR_TEMP}
    _attr_color_mode = ColorMode.COLOR_TEMP

    def __init__(self, coordinator: LukeRobertsCoordinator) -> None:
        super().__init__(coordinator, "downlight")

    @property
    def _part(self) -> PartState | None:
        return self.coordinator.data.downlight

    async def _async_set_part(self, part: PartState) -> None:
        await self.coordinator.async_set_downlight(part)
