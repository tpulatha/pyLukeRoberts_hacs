"""Config flow for the Luke Roberts integration."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ADDRESS
import probatio
from pylukeroberts import LukeRobertsError, LukeRobertsForbiddenError, LuvoLamp

from .const import DOMAIN, SERVICE_UUID

_LOGGER = logging.getLogger(__name__)


def _title(discovery_info: BluetoothServiceInfoBleak) -> str:
    """Name plus the end of the address, so that two lamps can be told apart."""
    address = discovery_info.address
    name = discovery_info.name
    if not name or name == address:
        return address
    return f"{name} {address.replace(':', '').replace('-', '')[-4:]}"


async def _async_validate(discovery_info: BluetoothServiceInfoBleak) -> str | None:
    """Connect once and ping the lamp; return an error key or None."""
    lamp = LuvoLamp(discovery_info.device, discovery_info.advertisement)
    try:
        await lamp.ping()
    except LukeRobertsForbiddenError:
        return "security_code"
    except LukeRobertsError:
        _LOGGER.debug("Cannot connect to %s", discovery_info.address, exc_info=True)
        return "cannot_connect"
    except Exception:
        _LOGGER.exception("Unexpected error while connecting to the lamp")
        return "unknown"
    finally:
        await lamp.stop()
    return None


class LukeRobertsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Luke Roberts lamps."""

    VERSION = 1

    def __init__(self) -> None:
        self._discovery_info: BluetoothServiceInfoBleak | None = None
        self._discovered_devices: dict[str, BluetoothServiceInfoBleak] = {}

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle a lamp discovered via Bluetooth."""
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        self._discovery_info = discovery_info
        self.context["title_placeholders"] = {"name": _title(discovery_info)}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm adding a discovered lamp."""
        assert self._discovery_info is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            if (error := await _async_validate(self._discovery_info)) is None:
                return self.async_create_entry(
                    title=_title(self._discovery_info),
                    data={CONF_ADDRESS: self._discovery_info.address},
                )
            errors["base"] = error
        self._set_confirm_only()
        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders={"name": _title(self._discovery_info)},
            errors=errors,
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle a flow started by the user: pick from discovered lamps."""
        errors: dict[str, str] = {}
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            discovery_info = self._discovered_devices[address]
            if (error := await _async_validate(discovery_info)) is None:
                return self.async_create_entry(
                    title=_title(discovery_info),
                    data={CONF_ADDRESS: address},
                )
            errors["base"] = error

        current_addresses = self._async_current_ids(include_ignore=False)
        for discovery_info in async_discovered_service_info(
            self.hass, connectable=True
        ):
            if (
                discovery_info.address in current_addresses
                or SERVICE_UUID not in discovery_info.service_uuids
            ):
                continue
            self._discovered_devices[discovery_info.address] = discovery_info

        if not self._discovered_devices:
            return self.async_abort(reason="no_devices_found")

        return self.async_show_form(
            step_id="user",
            data_schema=probatio.Schema(
                {
                    probatio.Required(CONF_ADDRESS): probatio.In(
                        {
                            address: f"{_title(info)} ({address})"
                            for address, info in self._discovered_devices.items()
                        }
                    )
                }
            ),
            errors=errors,
        )
