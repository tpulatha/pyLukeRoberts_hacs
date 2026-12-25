"""Tests for effects, the scene select and the scene step buttons."""

from __future__ import annotations

from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.components.light import ATTR_EFFECT, ATTR_EFFECT_LIST
from homeassistant.components.select import (
    ATTR_OPTION,
    ATTR_OPTIONS,
    DOMAIN as SELECT_DOMAIN,
    SERVICE_SELECT_OPTION,
)
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pylukeroberts import LukeRobertsConnectionError, Scene
import pytest

from .conftest import poll

MAIN = "light.luvo"
SCENE = "select.luvo_scene"


async def turn_on_effect(hass: HomeAssistant, effect: str) -> None:
    await hass.services.async_call(
        "light", "turn_on", {ATTR_ENTITY_ID: MAIN, ATTR_EFFECT: effect}, blocking=True
    )


async def press(hass: HomeAssistant, entity_id: str) -> None:
    await hass.services.async_call(
        BUTTON_DOMAIN, SERVICE_PRESS, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


async def test_scene_added_in_the_app_is_read_in_the_same_poll(
    hass: HomeAssistant, freezer, setup_integration, lamp
) -> None:
    lamp.scenes.append(Scene(7, "Neu"))
    lamp._enter_scene(7)
    lamp.update.reset_mock()
    await poll(hass, freezer)
    assert [call.kwargs for call in lamp.update.await_args_list] == [
        {"refresh_scenes": False, "disconnect_after": True},
        {"refresh_scenes": True, "disconnect_after": True},
    ]
    assert hass.states.get(SCENE).state == "Neu"
    assert hass.states.get(MAIN).attributes[ATTR_EFFECT] == "Neu"

    lamp.update.reset_mock()
    await poll(hass, freezer)
    lamp.update.assert_awaited_once()


async def test_scenes_with_equal_names(
    hass: HomeAssistant, freezer, setup_integration, lamp
) -> None:
    lamp.scenes.append(Scene(7, "Lesen"))
    lamp._enter_scene(7)
    await poll(hass, freezer)
    labels = ["Lesen (1)", "Entspannen", "Lesen (7)"]
    assert hass.states.get(MAIN).attributes[ATTR_EFFECT_LIST] == labels
    assert hass.states.get(MAIN).attributes[ATTR_EFFECT] == "Lesen (7)"
    assert hass.states.get(SCENE).attributes[ATTR_OPTIONS] == ["Off", *labels]
    assert hass.states.get(SCENE).state == "Lesen (7)"

    await turn_on_effect(hass, "Lesen (1)")
    lamp.activate.assert_awaited_once_with(1, brightness=None, kelvin=None)
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: SCENE, ATTR_OPTION: "Lesen (7)"},
        blocking=True,
    )
    lamp.select_scene.assert_awaited_once_with(7)


async def test_off_is_not_an_effect(
    hass: HomeAssistant, setup_integration, lamp
) -> None:
    with pytest.raises(ServiceValidationError) as exc:
        await turn_on_effect(hass, "Off")
    assert exc.value.translation_key == "unknown_effect"
    lamp.activate.assert_not_awaited()


async def test_scene_step_buttons(hass: HomeAssistant, setup_integration, lamp) -> None:
    await press(hass, "button.luvo_next_scene")
    lamp.next_scene_by_brightness.assert_awaited_with(1)
    assert hass.states.get(SCENE).state == "Entspannen"

    await press(hass, "button.luvo_previous_scene")
    lamp.next_scene_by_brightness.assert_awaited_with(-1)
    assert hass.states.get(SCENE).state == "Lesen"


async def test_scene_step_error_is_translated(
    hass: HomeAssistant, setup_integration, lamp
) -> None:
    lamp.next_scene_by_brightness.side_effect = LukeRobertsConnectionError("gone")
    with pytest.raises(HomeAssistantError) as exc:
        await press(hass, "button.luvo_next_scene")
    assert exc.value.translation_key == "command_failed"


async def test_unique_ids(hass: HomeAssistant, setup_integration) -> None:
    entries = er.async_entries_for_config_entry(
        er.async_get(hass), setup_integration.entry_id
    )
    mac = "aa:bb:cc:dd:ee:ff"
    assert {entry.entity_id: entry.unique_id for entry in entries} == {
        "light.luvo": mac,
        "light.luvo_uplight": f"{mac}-uplight",
        "light.luvo_downlight": f"{mac}-downlight",
        "select.luvo_scene": f"{mac}-scene",
        "button.luvo_next_scene": f"{mac}-next_scene",
        "button.luvo_previous_scene": f"{mac}-previous_scene",
    }
