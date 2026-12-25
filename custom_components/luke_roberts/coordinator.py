"""DataUpdateCoordinator for the Luke Roberts integration."""

from __future__ import annotations

import logging
import time

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
    UpdateFailedUnreachable,
)
from pylukeroberts import (
    LampState,
    LukeRobertsConnectionError,
    LukeRobertsError,
    LukeRobertsForbiddenError,
    LuvoLamp,
)

from .const import DOMAIN, SCENE_REFRESH_INTERVAL, UPDATE_INTERVAL

_LOGGER = logging.getLogger(__name__)

type LukeRobertsConfigEntry = ConfigEntry[LukeRobertsCoordinator]


def device_not_found_placeholders(hass: HomeAssistant, address: str) -> dict[str, str]:
    """Placeholders of the device_not_found message, including the reason."""
    return {
        "address": address,
        "reason": bluetooth.async_address_reachability_diagnostics(
            hass, address, bluetooth.BluetoothReachabilityIntent.CONNECTION
        ),
    }


def _update_failed(err: LukeRobertsError) -> UpdateFailed:
    """Translate a library error; an unreachable lamp is not worth an error log."""
    cls = (
        UpdateFailedUnreachable
        if isinstance(err, LukeRobertsConnectionError)
        else UpdateFailed
    )
    return cls(
        translation_domain=DOMAIN,
        translation_key="update_failed",
        translation_placeholders={"error": str(err)},
    )


class LukeRobertsCoordinator(DataUpdateCoordinator[LampState]):
    """Polls the lamp for its scene list and current scene."""

    config_entry: LukeRobertsConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: LukeRobertsConfigEntry,
        lamp: LuvoLamp,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {lamp.address}",
            update_interval=UPDATE_INTERVAL,
        )
        self.lamp = lamp
        self._scenes_read_at = 0.0
        self._security_code_issue_id = f"security_code_{entry.entry_id}"

    async def _async_setup(self) -> None:
        """Read the scene list once before the first poll."""
        try:
            await self.lamp.update_scenes()
        except LukeRobertsForbiddenError as err:
            # Permanent until the user removes the code in the app.
            self.async_create_security_code_issue()
            raise ConfigEntryError(
                translation_domain=DOMAIN, translation_key="security_code"
            ) from err
        except LukeRobertsError as err:
            raise _update_failed(err) from err
        self._scenes_read_at = time.monotonic()

    async def _async_update_data(self) -> LampState:
        address = self.lamp.address
        if not bluetooth.async_address_present(self.hass, address, connectable=True):
            raise UpdateFailedUnreachable(
                translation_domain=DOMAIN,
                translation_key="device_not_found",
                translation_placeholders=device_not_found_placeholders(
                    self.hass, address
                ),
            )
        refresh_scenes = (
            time.monotonic() - self._scenes_read_at
            > SCENE_REFRESH_INTERVAL.total_seconds()
        )
        try:
            # Release the connection right after polling so the lamp stays
            # available to the Luke Roberts app.
            state = await self.lamp.update(
                refresh_scenes=refresh_scenes, disconnect_after=True
            )
        except LukeRobertsForbiddenError as err:
            self.async_create_security_code_issue()
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="security_code"
            ) from err
        except LukeRobertsError as err:
            raise _update_failed(err) from err
        # Every poll sends a ping, so the lamp accepts commands (again).
        ir.async_delete_issue(self.hass, DOMAIN, self._security_code_issue_id)
        if refresh_scenes:
            self._scenes_read_at = time.monotonic()
        return state

    @callback
    def async_create_security_code_issue(self) -> None:
        """Tell the user that a security code makes the lamp reject commands."""
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._security_code_issue_id,
            config_entry_id=self.config_entry.entry_id,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key="security_code",
            translation_placeholders={"name": self.config_entry.title},
        )

    def async_publish_lamp_state(self) -> None:
        """Push the library's state to all entities after a command."""
        self.async_set_updated_data(self.lamp.state)
