"""Tests for the light and select entities."""

from __future__ import annotations

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_BRIGHTNESS_STEP_PCT,
    ATTR_COLOR_MODE,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_EFFECT_LIST,
    ATTR_HS_COLOR,
    ATTR_SUPPORTED_COLOR_MODES,
    DOMAIN as LIGHT_DOMAIN,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    ColorMode,
)
from homeassistant.components.select import (
    ATTR_OPTION,
    ATTR_OPTIONS,
    DOMAIN as SELECT_DOMAIN,
    SERVICE_SELECT_OPTION,
)
from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pylukeroberts import (
    Downlight,
    LukeRobertsConnectionError,
    LukeRobertsForbiddenError,
    Uplight,
)
from pylukeroberts.const import SCENE_DEFAULT
import pytest

from custom_components.luke_roberts.light import (
    brightness_to_percent,
    percent_to_brightness,
)

MAIN = "light.luvo"
UP = "light.luvo_uplight"
DOWN = "light.luvo_downlight"
SCENE = "select.luvo_scene"


async def turn_on(hass: HomeAssistant, entity_id: str, **data) -> None:
    await hass.services.async_call(
        LIGHT_DOMAIN,
        SERVICE_TURN_ON,
        {ATTR_ENTITY_ID: entity_id, **data},
        blocking=True,
    )


async def turn_off(hass: HomeAssistant, entity_id: str) -> None:
    await hass.services.async_call(
        LIGHT_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


async def test_main_light_state(hass: HomeAssistant, setup_integration) -> None:
    state = hass.states.get(MAIN)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_EFFECT] == "Lesen"
    assert state.attributes[ATTR_EFFECT_LIST] == ["Lesen", "Entspannen"]


async def test_turn_off_and_on(hass: HomeAssistant, setup_integration, lamp) -> None:
    await turn_off(hass, MAIN)
    lamp.switch_off.assert_awaited_once()
    assert hass.states.get(MAIN).state == STATE_OFF

    await turn_on(hass, MAIN)
    lamp.activate.assert_awaited_once_with(SCENE_DEFAULT, brightness=None, kelvin=None)
    state = hass.states.get(MAIN)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_EFFECT] == "Lesen"  # pushed immediately


async def test_effect_selects_scene(
    hass: HomeAssistant, setup_integration, lamp
) -> None:
    await turn_on(hass, MAIN, **{ATTR_EFFECT: "Entspannen"})
    lamp.activate.assert_awaited_once_with(2, brightness=None, kelvin=None)
    assert hass.states.get(MAIN).attributes[ATTR_EFFECT] == "Entspannen"
    assert hass.states.get(SCENE).state == "Entspannen"


async def test_unknown_effect_raises(
    hass: HomeAssistant, setup_integration, lamp
) -> None:
    with pytest.raises(ServiceValidationError):
        await turn_on(hass, MAIN, **{ATTR_EFFECT: "Disco"})
    lamp.activate.assert_not_awaited()


@pytest.mark.parametrize(("brightness", "percent"), [(1, 1), (128, 50), (255, 100)])
async def test_brightness_never_rounds_to_zero(
    hass: HomeAssistant, setup_integration, lamp, brightness, percent
) -> None:
    await turn_on(hass, MAIN, **{ATTR_BRIGHTNESS: brightness})
    lamp.activate.assert_awaited_once_with(None, brightness=percent, kelvin=None)


async def test_main_light_has_no_color(hass: HomeAssistant, setup_integration) -> None:
    attributes = hass.states.get(MAIN).attributes
    assert attributes[ATTR_SUPPORTED_COLOR_MODES] == [ColorMode.COLOR_TEMP]
    assert attributes[ATTR_COLOR_MODE] == ColorMode.COLOR_TEMP


@pytest.mark.parametrize("percent", range(1, 101))
def test_percentage_round_trip(percent: int) -> None:
    brightness = percent_to_brightness(percent)
    if percent >= 99:
        assert brightness == 255
    else:
        assert brightness < 255
        assert brightness_to_percent(brightness) == percent


async def test_everything_in_one_call(
    hass: HomeAssistant, setup_integration, lamp
) -> None:
    await turn_on(
        hass,
        MAIN,
        **{
            ATTR_EFFECT: "Entspannen",
            ATTR_BRIGHTNESS: 51,
            ATTR_COLOR_TEMP_KELVIN: 6000,
        },
    )
    lamp.activate.assert_awaited_once_with(2, brightness=20, kelvin=4000)
    attributes = hass.states.get(MAIN).attributes
    assert attributes[ATTR_EFFECT] == "Entspannen"
    assert attributes[ATTR_BRIGHTNESS] == 51
    assert attributes[ATTR_COLOR_TEMP_KELVIN] == 4000


@pytest.mark.parametrize(("step", "percent"), [(-10, 20), (10, 40)])
async def test_brightness_step_after_scene_change(
    hass: HomeAssistant, setup_integration, lamp, step, percent
) -> None:
    await turn_on(hass, MAIN, **{ATTR_EFFECT: "Entspannen"})  # 30 %
    await turn_on(hass, MAIN, **{ATTR_BRIGHTNESS_STEP_PCT: step})
    lamp.switch_off.assert_not_awaited()
    lamp.activate.assert_awaited_with(None, brightness=percent, kelvin=None)


async def test_brightness_step_without_reported_brightness(
    hass: HomeAssistant, setup_integration, lamp
) -> None:
    lamp.brightness = None
    await setup_integration.runtime_data.async_refresh()
    assert hass.states.get(MAIN).attributes[ATTR_BRIGHTNESS] == 255
    await turn_on(hass, MAIN, **{ATTR_BRIGHTNESS_STEP_PCT: -10})
    lamp.activate.assert_awaited_once_with(None, brightness=90, kelvin=None)


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({}, (SCENE_DEFAULT, None, None)),
        ({ATTR_BRIGHTNESS: 51}, (None, 20, None)),
        ({ATTR_COLOR_TEMP_KELVIN: 3500}, (SCENE_DEFAULT, None, 3500)),
        (
            {ATTR_BRIGHTNESS: 51, ATTR_COLOR_TEMP_KELVIN: 3500},
            (SCENE_DEFAULT, 20, 3500),
        ),
    ],
)
async def test_turn_on_with_stale_on_state(
    hass: HomeAssistant, setup_integration, lamp, data, expected
) -> None:
    lamp._enter_scene(0)  # switched off in the app since the last poll
    assert hass.states.get(MAIN).state == STATE_ON
    await turn_on(hass, MAIN, **data)
    scene_id, brightness, kelvin = expected
    lamp.activate.assert_awaited_once_with(
        scene_id, brightness=brightness, kelvin=kelvin
    )
    assert hass.states.get(MAIN).state == STATE_ON
    assert hass.states.get(MAIN).attributes[ATTR_EFFECT] == "Lesen"


async def test_turn_on_while_on_changes_nothing(
    hass: HomeAssistant, setup_integration, lamp
) -> None:
    await turn_on(hass, MAIN)
    lamp.activate.assert_not_awaited()


async def test_failure_between_scene_and_brightness(
    hass: HomeAssistant, setup_integration, lamp
) -> None:
    async def fail_after_scene(scene_id, **kwargs) -> None:
        await lamp._activate(scene_id)
        raise LukeRobertsConnectionError("gone")

    lamp.activate.side_effect = fail_after_scene
    with pytest.raises(HomeAssistantError):
        await turn_on(hass, MAIN, **{ATTR_EFFECT: "Entspannen", ATTR_BRIGHTNESS: 128})
    attributes = hass.states.get(MAIN).attributes
    assert attributes[ATTR_EFFECT] == "Entspannen"
    assert attributes[ATTR_BRIGHTNESS] == percent_to_brightness(30)


async def test_main_light_is_on_while_only_a_part_is_lit(
    hass: HomeAssistant, setup_integration, lamp
) -> None:
    await turn_off(hass, MAIN)
    await turn_on(hass, UP)
    state = hass.states.get(MAIN)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_EFFECT] is None
    assert hass.states.get(SCENE).state == "Off"


async def test_color_temp(hass: HomeAssistant, setup_integration, lamp) -> None:
    await turn_on(hass, MAIN, **{ATTR_COLOR_TEMP_KELVIN: 3500})
    lamp.activate.assert_awaited_once_with(None, brightness=None, kelvin=3500)
    assert hass.states.get(MAIN).attributes[ATTR_COLOR_TEMP_KELVIN] == 3500


async def test_scene_change_reverts_changes(
    hass: HomeAssistant, setup_integration, lamp
) -> None:
    await turn_on(hass, MAIN, **{ATTR_COLOR_TEMP_KELVIN: 3500})
    await turn_on(hass, DOWN, **{ATTR_BRIGHTNESS: 100})
    assert hass.states.get(DOWN).state == STATE_ON

    await turn_on(hass, MAIN, **{ATTR_EFFECT: "Entspannen"})
    assert hass.states.get(MAIN).attributes[ATTR_COLOR_TEMP_KELVIN] == 2800
    assert hass.states.get(DOWN).state == STATE_UNKNOWN

    await turn_off(hass, MAIN)
    assert hass.states.get(DOWN).state == STATE_OFF


async def test_uplight_uses_raw_brightness(
    hass: HomeAssistant, setup_integration, lamp
) -> None:
    await turn_on(hass, UP, **{ATTR_HS_COLOR: (200, 100), ATTR_BRIGHTNESS: 3})
    lamp.set_immediate_light.assert_awaited_with(
        uplight=Uplight(hue=200, saturation=255, brightness=3)
    )
    assert hass.states.get(UP).state == STATE_ON

    await turn_off(hass, UP)
    lamp.set_immediate_light.assert_awaited_with(
        uplight=Uplight(hue=200, saturation=255, brightness=0)
    )
    assert hass.states.get(UP).state == STATE_OFF


@pytest.mark.parametrize(
    ("data", "kelvin"),
    [
        ({}, 3000),
        ({ATTR_COLOR_TEMP_KELVIN: 3500}, 3500),
        ({ATTR_COLOR_TEMP_KELVIN: 6500}, 4000),
        ({ATTR_HS_COLOR: (200, 0)}, 3000),
        ({ATTR_HS_COLOR: (200, 0.1)}, 3000),  # rounds to 0 on the wire
    ],
)
async def test_white_uplight(
    hass: HomeAssistant, setup_integration, lamp, data, kelvin
) -> None:
    await turn_on(hass, UP, **data)
    lamp.set_immediate_light.assert_awaited_once_with(
        uplight=Uplight.white(kelvin=kelvin, brightness=255)
    )
    attributes = hass.states.get(UP).attributes
    assert attributes[ATTR_COLOR_MODE] == ColorMode.COLOR_TEMP
    assert attributes[ATTR_COLOR_TEMP_KELVIN] == kelvin


async def test_uplight_switches_between_color_and_white(
    hass: HomeAssistant, setup_integration, lamp
) -> None:
    await turn_on(hass, UP, **{ATTR_HS_COLOR: (240, 100), ATTR_BRIGHTNESS: 80})
    attributes = hass.states.get(UP).attributes
    assert attributes[ATTR_COLOR_MODE] == ColorMode.HS
    assert attributes[ATTR_HS_COLOR] == (240, 100)

    await turn_on(hass, UP, **{ATTR_COLOR_TEMP_KELVIN: 2900})
    lamp.set_immediate_light.assert_awaited_with(
        uplight=Uplight.white(kelvin=2900, brightness=80)
    )
    await turn_on(hass, UP, **{ATTR_HS_COLOR: (240, 0)})
    lamp.set_immediate_light.assert_awaited_with(
        uplight=Uplight.white(kelvin=2900, brightness=80)
    )


async def test_part_resends_its_last_values(
    hass: HomeAssistant, setup_integration, lamp
) -> None:
    await turn_on(hass, UP, **{ATTR_HS_COLOR: (240, 100), ATTR_BRIGHTNESS: 80})
    await turn_off(hass, UP)
    await turn_on(hass, UP)
    lamp.set_immediate_light.assert_awaited_with(
        uplight=Uplight(hue=240, saturation=255, brightness=80)
    )
    await turn_on(hass, DOWN, **{ATTR_COLOR_TEMP_KELVIN: 3300, ATTR_BRIGHTNESS: 40})
    await turn_off(hass, DOWN)
    await turn_on(hass, DOWN)
    lamp.set_immediate_light.assert_awaited_with(
        downlight=Downlight(kelvin=3300, brightness=40)
    )


async def test_turning_off_an_unknown_part(
    hass: HomeAssistant, setup_integration, lamp
) -> None:
    await turn_off(hass, UP)
    lamp.set_immediate_light.assert_awaited_once_with(
        uplight=Uplight.white(kelvin=3000, brightness=0)
    )
    assert hass.states.get(UP).state == STATE_OFF


async def test_downlight(hass: HomeAssistant, setup_integration, lamp) -> None:
    await turn_on(hass, DOWN, **{ATTR_COLOR_TEMP_KELVIN: 2800, ATTR_BRIGHTNESS: 10})
    lamp.set_immediate_light.assert_awaited_with(
        downlight=Downlight(kelvin=2800, brightness=10)
    )
    await turn_off(hass, DOWN)
    lamp.set_immediate_light.assert_awaited_with(
        downlight=Downlight(kelvin=2800, brightness=0)
    )


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (LukeRobertsForbiddenError(0xFC), "security_code"),
        (LukeRobertsConnectionError("gone"), "command_failed"),
    ],
)
async def test_command_errors_are_translated(
    hass: HomeAssistant, setup_integration, lamp, error, key
) -> None:
    lamp.switch_off.side_effect = error
    with pytest.raises(HomeAssistantError) as exc:
        await turn_off(hass, MAIN)
    assert exc.value.translation_key == key


async def test_scene_select(hass: HomeAssistant, setup_integration, lamp) -> None:
    state = hass.states.get(SCENE)
    assert state.state == "Lesen"
    assert state.attributes[ATTR_OPTIONS] == ["Off", "Lesen", "Entspannen"]

    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: SCENE, ATTR_OPTION: "Off"},
        blocking=True,
    )
    lamp.select_scene.assert_awaited_once_with(0)
    assert hass.states.get(MAIN).state == STATE_OFF
