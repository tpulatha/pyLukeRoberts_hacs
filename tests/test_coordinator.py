"""Tests for the record of the lamp state kept by the coordinator."""

from __future__ import annotations

from dataclasses import replace

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pylukeroberts import LukeRobertsConnectionError, LukeRobertsError
import pytest

from custom_components.luke_roberts.coordinator import (
    LukeRobertsCoordinator,
    PartState,
)

from .conftest import FakeLamp, poll

BLUE = PartState(is_on=True, brightness=200, hs_color=(240.0, 100.0))
WHITE = PartState(is_on=True, brightness=100, kelvin=2900)


@pytest.fixture
async def coordinator(setup_integration) -> LukeRobertsCoordinator:
    """A coordinator that knows both parts of the lamp."""
    coordinator = setup_integration.runtime_data
    await coordinator.async_set_uplight(BLUE)
    await coordinator.async_set_downlight(WHITE)
    assert parts(coordinator) == (BLUE, WHITE)
    return coordinator


def parts(
    coordinator: LukeRobertsCoordinator,
) -> tuple[PartState | None, PartState | None]:
    return coordinator.data.uplight, coordinator.data.downlight


async def test_poll_after_part_command_keeps_parts(
    hass: HomeAssistant, coordinator, freezer: FrozenDateTimeFactory
) -> None:
    await poll(hass, freezer)
    assert parts(coordinator) == (BLUE, WHITE)


@pytest.mark.parametrize(
    "command",
    [
        lambda c: c.async_select_scene(1),  # the active scene
        lambda c: c.async_select_scene(2),
        lambda c: c.async_turn_on(1),
        lambda c: c.async_turn_on(2, brightness=20, kelvin=3000),
        lambda c: c.async_turn_off(),
        lambda c: c.async_step_scene(1),
        lambda c: c.async_step_scene(-1),
    ],
)
async def test_scene_selection_forgets_parts(coordinator, command) -> None:
    await command(coordinator)
    assert parts(coordinator) == (None, None)


@pytest.mark.parametrize(
    "changes",
    [{"current_scene_id": 2}, {"brightness": 10}, {"kelvin": 3300}, {"is_on": False}],
)
async def test_change_from_outside_forgets_parts(
    hass: HomeAssistant, coordinator, lamp, freezer, changes
) -> None:
    for name, value in changes.items():
        setattr(lamp, name, value)
    await poll(hass, freezer)
    assert parts(coordinator) == (None, None)


async def test_failed_poll_forgets_parts(
    hass: HomeAssistant, coordinator, lamp, freezer
) -> None:
    lamp.update.side_effect = LukeRobertsConnectionError("gone")
    await poll(hass, freezer)
    lamp.update.side_effect = lamp._update
    await poll(hass, freezer)
    assert coordinator.last_update_success
    assert parts(coordinator) == (None, None)


async def test_main_brightness_keeps_parts(coordinator) -> None:
    await coordinator.async_turn_on(brightness=10)
    assert parts(coordinator) == (BLUE, WHITE)


async def test_main_color_temperature_changes_only_white_parts(coordinator) -> None:
    await coordinator.async_turn_on(kelvin=3700)
    assert parts(coordinator) == (BLUE, replace(WHITE, kelvin=3700))

    await coordinator.async_set_uplight(WHITE)
    await coordinator.async_turn_on(kelvin=3100)
    assert parts(coordinator) == (replace(WHITE, kelvin=3100),) * 2


async def test_brightness_that_switches_the_lamp_on_forgets_parts(
    coordinator, lamp
) -> None:
    await coordinator.async_turn_off()
    await coordinator.async_set_uplight(BLUE)  # lit alone, the scene stays Off
    assert coordinator.data.lamp.current_scene_id == 0
    lamp.is_on = False  # switched off elsewhere

    lamp.activate.reset_mock()
    await coordinator.async_turn_on(brightness=30)
    lamp.activate.assert_awaited_once_with(None, brightness=30, kelvin=None)
    assert coordinator.data.lamp.current_scene_id == 1
    assert parts(coordinator) == (None, None)


async def test_part_command_after_scene_change_elsewhere(coordinator, lamp) -> None:
    lamp._enter_scene(2)
    await coordinator.async_set_uplight(BLUE)
    assert coordinator.data.lamp.current_scene_id == 2
    assert parts(coordinator) == (BLUE, None)


async def test_command_failing_halfway_publishes_what_the_lamp_did(
    hass: HomeAssistant, coordinator, lamp: FakeLamp
) -> None:
    async def fail_after_scene(scene_id, **kwargs) -> None:
        await lamp._activate(scene_id)
        lamp.state = replace(lamp.state, brightness=None, kelvin=None)
        raise LukeRobertsError("brightness was not taken over")

    lamp.activate.side_effect = fail_after_scene
    with pytest.raises(HomeAssistantError):
        await coordinator.async_turn_on(2, brightness=20)
    assert coordinator.data.lamp.current_scene_id == 2
    assert parts(coordinator) == (None, None)
    assert hass.states.get("light.luvo").attributes["effect"] == "Entspannen"
    assert hass.states.get("light.luvo_uplight").state == "unknown"


async def test_failed_command_does_not_make_the_lamp_available(
    hass: HomeAssistant, coordinator, lamp, freezer
) -> None:
    lamp.update.side_effect = LukeRobertsConnectionError("gone")
    await poll(hass, freezer)
    lamp.switch_off.side_effect = LukeRobertsConnectionError("gone")
    with pytest.raises(HomeAssistantError):
        await coordinator.async_turn_off()
    assert not coordinator.last_update_success


async def test_failed_part_command_keeps_the_known_values(coordinator, lamp) -> None:
    lamp.set_immediate_light.side_effect = LukeRobertsConnectionError("gone")
    with pytest.raises(HomeAssistantError):
        await coordinator.async_set_uplight(WHITE)
    assert parts(coordinator) == (BLUE, WHITE)
