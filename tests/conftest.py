"""Fixtures for Luke Roberts integration tests."""

from __future__ import annotations

from collections.abc import Generator
from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock, patch

from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from freezegun.api import FrozenDateTimeFactory
from habluetooth import BluetoothServiceInfoBleak
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from pylukeroberts import Downlight, LampInfo, LampState, Scene, Uplight
from pylukeroberts.const import SCENE_DEFAULT, SERVICE_UUID
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.luke_roberts.const import DOMAIN, UPDATE_INTERVAL

ADDRESS = "AA:BB:CC:DD:EE:FF"

SCENES = (Scene(0, "Off"), Scene(1, "Lesen"), Scene(2, "Entspannen"))


def make_service_info(
    address: str = ADDRESS, service_uuids: list[str] | None = None
) -> BluetoothServiceInfoBleak:
    uuids = [SERVICE_UUID] if service_uuids is None else service_uuids
    return BluetoothServiceInfoBleak(
        name="Luvo",
        address=address,
        rssi=-60,
        manufacturer_data={},
        service_data={},
        service_uuids=uuids,
        source="local",
        device=BLEDevice(address, "Luvo", None),
        advertisement=AdvertisementData(
            local_name="Luvo",
            manufacturer_data={},
            service_data={},
            service_uuids=uuids,
            tx_power=None,
            rssi=-60,
            platform_data=(),
        ),
        connectable=True,
        time=0,
        tx_power=None,
    )


async def poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Advance time to the next poll and wait for it."""
    freezer.tick(UPDATE_INTERVAL)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


# Scene id: brightness in percent, color temperature
SCENE_LIGHT = {0: (0, 2700), 1: (60, 3000), 2: (30, 2800)}
DEFAULT_SCENE = 1


DEVICE_INFO = LampInfo(
    manufacturer="Luke Roberts",
    model="LRF01D",
    serial_number="SN-12345",
    hardware_version="6",
    firmware_version="0300",
    software_version="1.3.1",
)


class FakeLamp:
    """Stand-in for pylukeroberts.LuvoLamp.

    The attributes are the real lamp, so a test changes them to act as the phone
    app. ``state`` is what the library knows: it changes only when it reads.
    """

    def __init__(self, *args, **kwargs) -> None:
        self.address = ADDRESS
        self.name = "Luvo"
        self.is_connected = False
        self.device_info: LampInfo | None = None
        self.scenes = list(SCENES)
        self._enter_scene(1)
        self.state = LampState(
            is_on=False, current_scene_id=0, current_scene_name=None, scenes=()
        )
        self.ping = AsyncMock(return_value=2)
        self.stop = AsyncMock()
        self.update_scenes = AsyncMock(side_effect=self._update_scenes)
        self.read_device_info = AsyncMock(side_effect=self._read_device_info)
        self.update = AsyncMock(side_effect=self._update)
        self.activate = AsyncMock(side_effect=self._activate)
        self.select_scene = AsyncMock(side_effect=self._activate)
        self.switch_off = AsyncMock(side_effect=self._switch_off)
        self.next_scene_by_brightness = AsyncMock(side_effect=self._next_scene)
        self.set_immediate_light = AsyncMock(side_effect=self._set_immediate_light)
        self.set_ble_device_and_advertisement_data = MagicMock()

    def _enter_scene(self, scene_id: int) -> None:
        if scene_id == SCENE_DEFAULT:
            scene_id = DEFAULT_SCENE
        self.current_scene_id = scene_id
        self.is_on = scene_id != 0
        self.brightness, self.kelvin = SCENE_LIGHT.get(scene_id, (50, 3000))

    def _read(self) -> LampState:
        scenes = self.state.scenes
        self.state = LampState(
            is_on=self.is_on,
            current_scene_id=self.current_scene_id,
            current_scene_name=next(
                (s.name for s in scenes if s.id == self.current_scene_id), None
            ),
            scenes=scenes,
            brightness=self.brightness,
            kelvin=self.kelvin,
        )
        return self.state

    async def _read_device_info(self) -> LampInfo:
        self.device_info = DEVICE_INFO
        return self.device_info

    async def _update_scenes(self) -> None:
        self.state = replace(self.state, scenes=tuple(self.scenes))

    async def _update(
        self, *, refresh_scenes: bool = False, disconnect_after: bool = False
    ) -> LampState:
        if refresh_scenes or not self.state.scenes:
            await self._update_scenes()
        return self._read()

    async def _activate(
        self,
        scene_id: int | None = None,
        *,
        brightness: int | None = None,
        kelvin: int | None = None,
    ) -> LampState:
        assert (scene_id, brightness, kelvin) != (None, None, None)
        if scene_id is not None:
            self._enter_scene(scene_id)
        elif not self.is_on:
            self._enter_scene(DEFAULT_SCENE)
        if brightness is not None:
            self.brightness = min(brightness, 99)
        if kelvin is not None:
            self.kelvin = kelvin
        return self._read()

    async def _switch_off(self) -> None:
        await self._activate(0)

    async def _next_scene(self, direction: int) -> None:
        ids = [scene.id for scene in self.scenes]
        index = ids.index(self.current_scene_id) + direction
        if index in range(1, len(ids)):  # stops at both ends, never selects Off
            self._enter_scene(ids[index])
        self._read()

    async def _set_immediate_light(
        self, uplight: Uplight | None = None, downlight: Downlight | None = None
    ) -> None:
        if not self.is_on:
            self.is_on = True
            self.brightness = 49
        if downlight is not None:
            self.kelvin = downlight.kelvin
        self._read()


@pytest.fixture(autouse=True)
def auto_enable_bluetooth(enable_bluetooth):
    """Set up the mocked Bluetooth stack in every test."""
    return


@pytest.fixture
def lamp() -> Generator[FakeLamp]:
    fake = FakeLamp()
    with (
        patch("custom_components.luke_roberts.LuvoLamp", return_value=fake),
        patch(
            "custom_components.luke_roberts.bluetooth.async_ble_device_from_address",
            return_value=BLEDevice(ADDRESS, "Luvo", None),
        ),
        patch(
            "custom_components.luke_roberts.entity.bluetooth.async_address_present",
            return_value=True,
        ),
    ):
        yield fake


@pytest.fixture
def config_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS}, title="Luvo"
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def setup_integration(
    hass: HomeAssistant, config_entry: MockConfigEntry, lamp: FakeLamp
) -> MockConfigEntry:
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry
