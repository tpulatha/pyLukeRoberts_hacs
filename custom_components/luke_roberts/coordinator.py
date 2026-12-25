"""DataUpdateCoordinator for the Luke Roberts integration."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
import logging
import time

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError, HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
    UpdateFailedUnreachable,
)
from pylukeroberts import (
    Downlight,
    LampState,
    LukeRobertsConnectionError,
    LukeRobertsError,
    LukeRobertsForbiddenError,
    LuvoLamp,
    Uplight,
)
from pylukeroberts.const import SCENE_DEFAULT

from .const import DOMAIN, SCENE_REFRESH_INTERVAL, UPDATE_INTERVAL

_LOGGER = logging.getLogger(__name__)

type LukeRobertsConfigEntry = ConfigEntry[LukeRobertsCoordinator]


@dataclass(frozen=True)
class PartState:
    """What an uplight or downlight was last told.

    A part is white (``kelvin``) or colored (``hs_color``). While it is off, the
    other values are the ones it had before.
    """

    is_on: bool
    brightness: int  # 1..255
    kelvin: int | None = None
    hs_color: tuple[float, float] | None = None


@dataclass(frozen=True)
class LukeRobertsData:
    """Everything the entities know about the lamp.

    ``lamp`` is read from the lamp. The parts cannot be read; None means that
    the active scene defines them.
    """

    lamp: LampState
    uplight: PartState | None = None
    downlight: PartState | None = None

    @property
    def scene_labels(self) -> dict[int, str]:
        """Unique label of each scene by id; equal names get the id appended."""
        names = Counter(scene.name for scene in self.lamp.scenes)
        return {
            scene.id: scene.name
            if names[scene.name] == 1
            else f"{scene.name} ({scene.id})"
            for scene in self.lamp.scenes
        }


def saturation_to_byte(saturation: float) -> int:
    """HA saturation 0..100 to the lamp's 0..255."""
    return round(saturation * 255 / 100)


def _uplight_packet(part: PartState) -> Uplight:
    brightness = part.brightness if part.is_on else 0
    if part.hs_color is not None:
        hue, saturation = part.hs_color
        return Uplight(
            hue=hue, saturation=saturation_to_byte(saturation), brightness=brightness
        )
    assert part.kelvin is not None
    return Uplight.white(kelvin=part.kelvin, brightness=brightness)


def _downlight_packet(part: PartState) -> Downlight:
    assert part.kelvin is not None
    return Downlight(
        kelvin=part.kelvin, brightness=part.brightness if part.is_on else 0
    )


def _reported_light(state: LampState) -> tuple[int, bool, int | None, int | None]:
    """The values that only differ between polls if someone else changed them."""
    return (state.current_scene_id, state.is_on, state.brightness, state.kelvin)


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


class LukeRobertsCoordinator(DataUpdateCoordinator[LukeRobertsData]):
    """Polls the lamp and runs all commands, so that its state has one owner."""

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
        """Read what rarely changes once before the first poll."""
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
        try:
            await self.lamp.read_device_info()
        except LukeRobertsError as err:
            # Only shown on the device page, the lamp works without it.
            _LOGGER.debug("Reading the device information failed: %s", err)

    async def _async_update_data(self) -> LukeRobertsData:
        try:
            state = await self._async_poll()
        except UpdateFailed:
            # The lamp may have lost power, which reverts the parts.
            if self.data is not None:
                self._forget_parts()
            raise
        return self._data_after_read(state)

    async def _async_poll(self) -> LampState:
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
            if not refresh_scenes and state.current_scene_name is None:
                # A scene added in the app. This still uses the same connection.
                refresh_scenes = True
                state = await self.lamp.update(
                    refresh_scenes=True, disconnect_after=True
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

    # --- one record of the lamp state --------------------------------------

    def _forget_parts(self) -> None:
        self.data = LukeRobertsData(lamp=self.data.lamp)

    def _data_after_read(self, state: LampState) -> LukeRobertsData:
        """Combine a state read without a command with what the parts were told."""
        if self.data is None or _reported_light(state) != _reported_light(
            self.data.lamp
        ):
            return LukeRobertsData(lamp=state)
        return replace(self.data, lamp=state)

    def _take_over_lamp_state(self) -> None:
        """Take over the library's state, which each command has read back."""
        state = self.lamp.state
        if state.current_scene_id != self.data.lamp.current_scene_id:
            self._forget_parts()
        self.data = replace(self.data, lamp=state)

    @contextmanager
    def _command(self) -> Iterator[None]:
        """Translate library errors and publish the state, also after a failure."""
        succeeded = False
        try:
            yield
            succeeded = True
        except LukeRobertsForbiddenError as err:
            self.async_create_security_code_issue()
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="security_code"
            ) from err
        except LukeRobertsError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        finally:
            self._take_over_lamp_state()
            if succeeded:
                self.async_set_updated_data(self.data)
            else:
                # Must not count as a successful update.
                self.async_update_listeners()

    # --- commands ----------------------------------------------------------

    async def async_turn_on(
        self,
        scene_id: int | None = None,
        *,
        brightness: int | None = None,
        kelvin: int | None = None,
    ) -> None:
        """Switch on with everything requested; brightness is in percent."""
        with self._command():
            if scene_id is None:
                # The lamp may have been switched off elsewhere since the last poll.
                self.data = self._data_after_read(await self.lamp.update())
                if self.data.lamp.is_on:
                    if brightness is None and kelvin is None:
                        return
                elif brightness is None or kelvin is not None:
                    scene_id = SCENE_DEFAULT
                # Otherwise the brightness alone switches the lamp on, dimmed.
            if scene_id is not None:
                self._forget_parts()
            await self.lamp.activate(scene_id, brightness=brightness, kelvin=kelvin)
            self._take_over_lamp_state()
            if kelvin is not None:
                self._set_kelvin_of_white_parts(kelvin)

    def _set_kelvin_of_white_parts(self, kelvin: int) -> None:
        def with_kelvin(part: PartState | None) -> PartState | None:
            if part is None or part.hs_color is not None:
                return part
            return replace(part, kelvin=kelvin)

        self.data = replace(
            self.data,
            uplight=with_kelvin(self.data.uplight),
            downlight=with_kelvin(self.data.downlight),
        )

    async def async_turn_off(self) -> None:
        """Switch the whole lamp off."""
        with self._command():
            self._forget_parts()
            await self.lamp.switch_off()

    async def async_select_scene(self, scene_id: int) -> None:
        """Select a scene, which reverts all changes even if it is active."""
        with self._command():
            self._forget_parts()
            await self.lamp.select_scene(scene_id)

    async def async_step_scene(self, direction: int) -> None:
        """Select the next (1) or previous (-1) scene in the order of the app."""
        with self._command():
            self._forget_parts()
            await self.lamp.next_scene_by_brightness(direction)

    async def async_set_uplight(self, part: PartState) -> None:
        """Change only the uplight."""
        with self._command():
            await self.lamp.set_immediate_light(uplight=_uplight_packet(part))
            self._take_over_lamp_state()
            self.data = replace(self.data, uplight=part)

    async def async_set_downlight(self, part: PartState) -> None:
        """Change only the downlight."""
        with self._command():
            await self.lamp.set_immediate_light(downlight=_downlight_packet(part))
            self._take_over_lamp_state()
            self.data = replace(self.data, downlight=part)
