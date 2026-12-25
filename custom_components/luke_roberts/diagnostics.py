"""Diagnostics support for the Luke Roberts integration."""

from __future__ import annotations

from dataclasses import asdict
import re
from typing import Any

from homeassistant.components import bluetooth
from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant

from .coordinator import LukeRobertsConfigEntry, PartState

TO_REDACT = {CONF_ADDRESS, "title", "unique_id", "serial_number"}


def _without_address(text: str, address: str) -> str:
    """Remove the address, with any separator or none, in upper or lower case."""
    digits = re.sub("[^0-9A-Za-z]", "", address)
    return re.sub("[:_-]?".join(digits), REDACTED, text, flags=re.IGNORECASE)


def _error(err: BaseException | None, address: str) -> dict[str, str] | None:
    if err is None:
        return None
    return {
        "type": type(err).__name__,
        "message": _without_address(str(err), address),
    }


def _part(part: PartState | None) -> dict[str, Any] | None:
    """What the part was last told; None while the scene defines it."""
    return None if part is None else asdict(part)


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: LukeRobertsConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    lamp = coordinator.lamp
    data = coordinator.data
    state = data.lamp
    info = lamp.device_info
    return {
        "entry": async_redact_data(
            {
                "title": entry.title,
                "unique_id": entry.unique_id,
                "data": dict(entry.data),
            },
            TO_REDACT,
        ),
        "device_info": None
        if info is None
        else async_redact_data(asdict(info), TO_REDACT),
        "lamp": {
            "is_on": state.is_on,
            "is_connected": lamp.is_connected,
            "current_scene_id": state.current_scene_id,
            "current_scene_name": state.current_scene_name,
            "scenes": [{"id": scene.id, "name": scene.name} for scene in state.scenes],
        },
        "uplight": _part(data.uplight),
        "downlight": _part(data.downlight),
        "bluetooth": {
            "address_present": bluetooth.async_address_present(
                hass, lamp.address, connectable=True
            ),
        },
        "coordinator": {
            "last_update_success": coordinator.last_update_success,
            "last_exception": _error(coordinator.last_exception, lamp.address),
        },
    }
