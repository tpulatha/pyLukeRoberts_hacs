"""Tests for setup, unload, polling and diagnostics."""

from __future__ import annotations

import logging
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from pylukeroberts import (
    LukeRobertsBadCommandError,
    LukeRobertsConnectionError,
    LukeRobertsForbiddenError,
)
import pytest
from pytest_homeassistant.components.diagnostics import (
    get_diagnostics_for_config_entry,
)

from custom_components.luke_roberts.const import (
    DOMAIN,
    SCENE_REFRESH_INTERVAL,
)
from custom_components.luke_roberts.diagnostics import _without_address

from .conftest import ADDRESS, poll

LOGGER_NAME = "custom_components.luke_roberts.coordinator"


def log_levels(caplog: pytest.LogCaptureFixture) -> list[int]:
    """Levels above debug that the coordinator logged."""
    return [
        record.levelno
        for record in caplog.records
        if record.name == LOGGER_NAME and record.levelno > logging.DEBUG
    ]


async def test_setup_and_unload(hass: HomeAssistant, setup_integration, lamp) -> None:
    entry = setup_integration
    assert entry.state is ConfigEntryState.LOADED
    lamp.update_scenes.assert_awaited_once()
    lamp.update.assert_awaited_once_with(refresh_scenes=False, disconnect_after=True)
    assert hass.states.get("light.luvo").state == STATE_ON

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    lamp.stop.assert_awaited()


async def test_setup_device_not_found(hass: HomeAssistant, config_entry, lamp) -> None:
    with patch(
        "custom_components.luke_roberts.bluetooth.async_ble_device_from_address",
        return_value=None,
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    placeholders = config_entry.error_reason_translation_placeholders
    assert placeholders["address"] == ADDRESS
    assert placeholders["reason"]


async def test_setup_connection_error_retries(
    hass: HomeAssistant, config_entry, lamp
) -> None:
    lamp.update_scenes.side_effect = LukeRobertsConnectionError("timeout")
    await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


def lamp_device(hass: HomeAssistant, entry) -> dr.DeviceEntry:
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, dr.format_mac(ADDRESS)), entry.entry_id
    )
    assert device is not None
    return device


async def test_device_info(hass: HomeAssistant, setup_integration, lamp) -> None:
    lamp.read_device_info.assert_awaited_once()
    device = lamp_device(hass, setup_integration)
    assert device.manufacturer == "Luke Roberts"
    assert device.model == "Luvo"
    assert device.model_id == "LRF01D"
    assert device.sw_version == "1.3.1"
    assert device.hw_version == "6"
    assert device.serial_number == "SN-12345"


async def test_device_info_failure_does_not_stop_setup(
    hass: HomeAssistant, config_entry, lamp, caplog: pytest.LogCaptureFixture
) -> None:
    lamp.read_device_info.side_effect = LukeRobertsConnectionError("gone")
    caplog.set_level(logging.DEBUG)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED
    assert hass.states.get("light.luvo").state == STATE_ON
    assert lamp_device(hass, config_entry).sw_version is None
    assert log_levels(caplog) == []
    assert "Reading the device information failed: gone" in caplog.text


async def test_device_info_failure_keeps_known_values(
    hass: HomeAssistant, setup_integration, lamp
) -> None:
    lamp.device_info = None
    lamp.read_device_info.side_effect = LukeRobertsConnectionError("gone")
    await hass.config_entries.async_reload(setup_integration.entry_id)
    await hass.async_block_till_done()
    assert lamp_device(hass, setup_integration).sw_version == "1.3.1"


async def test_setup_security_code_is_permanent(
    hass: HomeAssistant, config_entry, lamp
) -> None:
    lamp.update_scenes.side_effect = LukeRobertsForbiddenError(0xFC)
    await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_ERROR


async def test_poll_failure_marks_unavailable(
    hass: HomeAssistant, setup_integration, lamp, freezer: FrozenDateTimeFactory
) -> None:
    lamp.update.side_effect = LukeRobertsConnectionError("gone")
    await poll(hass, freezer)
    assert hass.states.get("light.luvo").state == STATE_UNAVAILABLE


async def test_poll_skipped_while_lamp_is_not_seen(
    hass: HomeAssistant,
    setup_integration,
    lamp,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    lamp.update.reset_mock()
    caplog.clear()
    caplog.set_level(logging.DEBUG)
    with patch(
        "custom_components.luke_roberts.coordinator.bluetooth.async_address_present",
        return_value=False,
    ):
        await poll(hass, freezer)
        await poll(hass, freezer)
        assert hass.states.get("light.luvo").state == STATE_UNAVAILABLE
    lamp.update.assert_not_awaited()
    assert log_levels(caplog) == [logging.INFO]

    await poll(hass, freezer)
    lamp.update.assert_awaited_once()
    assert hass.states.get("light.luvo").state == STATE_ON


@pytest.mark.parametrize(
    ("error", "level"),
    [
        (LukeRobertsConnectionError("gone"), logging.INFO),
        (LukeRobertsBadCommandError(0xBC), logging.ERROR),
    ],
)
async def test_poll_failure_is_logged_once(
    hass: HomeAssistant,
    setup_integration,
    lamp,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    error,
    level,
) -> None:
    caplog.clear()
    caplog.set_level(logging.DEBUG)
    lamp.update.side_effect = error
    await poll(hass, freezer)
    await poll(hass, freezer)
    assert log_levels(caplog) == [level]


def security_code_issue(hass: HomeAssistant, entry) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, f"security_code_{entry.entry_id}")


async def test_security_code_issue_from_setup(
    hass: HomeAssistant, config_entry, lamp
) -> None:
    lamp.update_scenes.side_effect = LukeRobertsForbiddenError(0xFC)
    await hass.config_entries.async_setup(config_entry.entry_id)
    issue = security_code_issue(hass, config_entry)
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.ERROR
    assert not issue.is_fixable
    assert issue.config_entry_id == config_entry.entry_id

    # Code removed in the app, integration reloaded.
    lamp.update_scenes.side_effect = None
    await hass.config_entries.async_reload(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.LOADED
    assert security_code_issue(hass, config_entry) is None


async def test_security_code_issue_from_poll(
    hass: HomeAssistant, setup_integration, lamp, freezer: FrozenDateTimeFactory
) -> None:
    assert security_code_issue(hass, setup_integration) is None

    lamp.update.side_effect = LukeRobertsForbiddenError(0xFC)
    await poll(hass, freezer)
    assert security_code_issue(hass, setup_integration) is not None
    await poll(hass, freezer)
    assert security_code_issue(hass, setup_integration) is not None

    lamp.update.side_effect = lamp._update
    await poll(hass, freezer)
    assert security_code_issue(hass, setup_integration) is None


async def test_security_code_issue_from_command(
    hass: HomeAssistant, setup_integration, lamp, freezer: FrozenDateTimeFactory
) -> None:
    lamp.switch_off.side_effect = LukeRobertsForbiddenError(0xFC)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "light", "turn_off", {"entity_id": "light.luvo"}, blocking=True
        )
    assert security_code_issue(hass, setup_integration) is not None

    await poll(hass, freezer)
    assert security_code_issue(hass, setup_integration) is None


async def test_scene_list_is_refreshed_periodically(
    hass: HomeAssistant, setup_integration, lamp
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator._scenes_read_at -= SCENE_REFRESH_INTERVAL.total_seconds() + 1
    await coordinator.async_refresh()
    lamp.update.assert_awaited_with(refresh_scenes=True, disconnect_after=True)


async def test_diagnostics(hass: HomeAssistant, hass_client, setup_integration) -> None:
    diag = await get_diagnostics_for_config_entry(hass, hass_client, setup_integration)
    assert diag["entry"]["data"]["address"] == "**REDACTED**"
    assert diag["lamp"]["current_scene_name"] == "Lesen"
    assert len(diag["lamp"]["scenes"]) == 3
    assert ADDRESS not in str(diag)
    assert diag["device_info"]["model"] == "LRF01D"
    assert diag["device_info"]["software_version"] == "1.3.1"
    assert diag["device_info"]["serial_number"] == "**REDACTED**"
    assert "SN-12345" not in str(diag)
    assert diag["uplight"] is None
    assert diag["downlight"] is None
    assert diag["coordinator"]["last_exception"] is None


async def test_diagnostics_contain_parts(
    hass: HomeAssistant, hass_client, setup_integration, lamp
) -> None:
    lamp.device_info = None
    await hass.services.async_call(
        "light",
        "turn_on",
        {"entity_id": "light.luvo_uplight", "hs_color": [120, 50], "brightness": 80},
        blocking=True,
    )
    diag = await get_diagnostics_for_config_entry(hass, hass_client, setup_integration)
    assert diag["uplight"] == {
        "is_on": True,
        "brightness": 80,
        "kelvin": None,
        "hs_color": [120, 50],
    }
    assert diag["downlight"] is None
    assert diag["device_info"] is None


@pytest.mark.parametrize(
    "address",
    [
        ADDRESS,
        ADDRESS.lower(),
        ADDRESS.replace(":", "_"),
        ADDRESS.replace(":", "-"),
        ADDRESS.replace(":", "_").lower(),
        ADDRESS.replace(":", ""),
    ],
)
async def test_diagnostics_error_without_address(
    hass: HomeAssistant,
    hass_client,
    setup_integration,
    lamp,
    freezer: FrozenDateTimeFactory,
    address,
) -> None:
    lamp.update.side_effect = LukeRobertsConnectionError(f"dev_{address} is gone")
    await poll(hass, freezer)
    diag = await get_diagnostics_for_config_entry(hass, hass_client, setup_integration)
    assert diag["coordinator"]["last_exception"] == {
        "type": "UpdateFailedUnreachable",
        "message": "Unable to read the lamp state: dev_**REDACTED** is gone",
    }
    assert address not in str(diag)


def test_macos_address_is_removed() -> None:
    """CoreBluetooth replaces the address with a UUID."""
    uuid = "12345678-ABCD-EF01-2345-6789ABCDEF01"
    assert _without_address(f"{uuid.lower()} gone", uuid) == "**REDACTED** gone"
