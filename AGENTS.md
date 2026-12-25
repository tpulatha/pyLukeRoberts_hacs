# Luke Roberts for Home Assistant: guide for AI agents

Home Assistant custom integration (domain `luke_roberts`, distributed through HACS) for Luke Roberts "Luvo" lamps.
It contains no Bluetooth protocol code: everything on the wire is done by the `pylukeroberts` library from the sibling repo.

| Repo | Local path | GitHub | Role |
|---|---|---|---|
| HA integration (this one) | `../pyLukeRoberts_hacs` | `tpulatha/pyLukeRoberts_hacs` | Config flow, coordinator, entities |
| Library | `../pyLukeRoberts` | `tpulatha/pyLukeRoberts` | BLE protocol, connection handling, typed errors |

For lamp behaviour and the wire protocol read `../pyLukeRoberts/PROTOCOL.md`; for the library's internals read `../pyLukeRoberts/AGENTS.md`.
If a change needs new lamp functionality, it goes into the library first, gets released, and the pin here is bumped.

## Layout

```
custom_components/luke_roberts/
  __init__.py       setup and unload of a config entry, creates LuvoLamp and coordinator
  config_flow.py    Bluetooth discovery step and manual pick-from-list step
  coordinator.py    LukeRobertsCoordinator, polls LampState
  entity.py         LukeRobertsEntity base: device info, availability, error translation
  light.py          main light, uplight, downlight
  select.py         scene select
  diagnostics.py    redacted diagnostics dump
  const.py          DOMAIN, poll intervals; re-exports SERVICE_UUID from the library
  manifest.json     Bluetooth matcher, library pin, integration version
  translations/en.json, translations/de.json (en.json is the source)
  icons.json, brand/
tests/              pytest-homeassistant suite, library fully faked
hacs.json           HACS metadata and minimum HA version
config/             gitignored local HA instance for manual testing
venv/               gitignored HA runtime environment for config/
.venv-test/         gitignored test environment
```

## Lamp facts that shape the design

- The lamp accepts one BLE connection at a time, and the vendor's phone app wants that connection too.
- Only the scene list and the current scene id can be read. Brightness, color and color temperature are write-only.
- On and off are scenes: off is scene 0, on selects the lamp's default scene.
- Brightness and color changes are temporary modifications of the active scene. The lamp drops them on a scene change or power cycle.
- A security code set in the vendor app makes the lamp reject every command.

## Runtime flow

**Setup** (`__init__.py`).
The address from the config entry is resolved to a `BLEDevice`; if no adapter or proxy sees the lamp, setup raises `ConfigEntryNotReady`.
`LuvoLamp` gets a `ble_device_callback` so that every reconnect uses the best current adapter or ESPHome proxy, and a Bluetooth callback keeps feeding it fresh advertisements.
The coordinator is stored in `entry.runtime_data` (type alias `LukeRobertsConfigEntry`). `lamp.stop` runs on unload.

**Polling** (`coordinator.py`).
`_async_setup` reads the scene list once. `_async_update_data` runs every 60 s (`UPDATE_INTERVAL`) and calls `lamp.update(refresh_scenes=..., disconnect_after=True)`.
`disconnect_after=True` releases the connection immediately so the phone app can still reach the lamp.
The scene list is re-read every 30 min (`SCENE_REFRESH_INTERVAL`).
Coordinator data is the library's immutable `LampState` (`is_on`, `current_scene_id`, `current_scene_name`, `scenes`).

**Commands** (`entity.py`).
Entities wrap every lamp call in `_async_lamp_call(coro)`, which translates library errors into `HomeAssistantError` and then calls `coordinator.async_publish_lamp_state()`.
That pushes the library's locally updated state to all entities right away, with no extra poll.
`PARALLEL_UPDATES = 1` on both platforms; the library also serializes internally.

**Scene changes** (`entity.py`).
`LukeRobertsEntity._handle_coordinator_update` compares the scene id with the last one seen and calls `_handle_scene_change()` when it differs, whether the change came from HA, the app or the lamp's switch.
Subclasses override it to throw away optimistic state that the lamp has just reverted.

**Availability.**
Coordinator success and `bluetooth.async_address_present(..., connectable=True)` must both hold.

## Entities

One device per lamp. Unique ids are the formatted MAC, with `-<key>` appended for the non-main entities.

| Entity | Class | Unique id | Reads | Writes |
|---|---|---|---|---|
| `light.<name>` | `LukeRobertsLight` | `<mac>` | on/off and effect from polled state; brightness, color, color temperature optimistic | see below |
| `light.<name>_uplight` | `LukeRobertsUplight` | `<mac>-uplight` | assumed state | `set_immediate_light(uplight=Uplight(...))` |
| `light.<name>_downlight` | `LukeRobertsDownlight` | `<mac>-downlight` | assumed state | `set_immediate_light(downlight=Downlight(...))` |
| `select.<name>_scene` | `LukeRobertsSceneSelect` | `<mac>-scene` | polled scene | `select_scene(id)` |

**Main light** `async_turn_on` runs these steps in order inside one `_async_lamp_call`:

1. `effect` given: `select_scene(id)`. Otherwise, if the lamp is off: `switch_on()`.
2. `color_temp_kelvin` given: `set_color_temperature()` after clamping to 2700..4000. This drives the downlight.
3. `hs_color` given: `set_immediate_light(uplight=Uplight(hue, saturation, brightness=255))`. This drives the uplight at full uplight brightness.
4. `brightness` given: `set_brightness(percent)`, which dims the whole scene.

Effects are the scene names without the Off scene; the scene select includes Off.
Scenes are matched by name, so two scenes with the same name resolve to the first.
On a scene change the main light resets brightness, color temperature and HS color to `None`.

**Uplight and downlight** have `assumed_state = True`. Turning them off sends brightness 0.
On a scene change `is_on` becomes `False` if the lamp is off and `None` (unknown) otherwise.
Defaults before first use: uplight HS `(30, 100)`, downlight 3000 K, brightness 255.

## Unit conversions

| HA value | Library call | Conversion |
|---|---|---|
| brightness 1..255 (main light) | `set_brightness(percent)` | `brightness_to_percent`: ceil to 1..100, so a lit lamp never rounds to 0 % |
| brightness 1..255 (uplight, downlight) | `Uplight`/`Downlight(brightness=)` | passed through, the dataclasses take raw 0..255 |
| saturation 0..100 | `Uplight(saturation=)` | `saturation_to_byte`: round to 0..255 |
| hue 0..360 | `Uplight(hue=)` | passed through |
| Kelvin | all | `clamp_kelvin` to `MIN_KELVIN`..`MAX_KELVIN` |

## Errors

| Library exception | Where | Result |
|---|---|---|
| `LukeRobertsForbiddenError` | config flow | form error `security_code` |
| other `LukeRobertsError` | config flow | form error `cannot_connect` |
| any other exception | config flow | logged with traceback, form error `unknown` |
| `LukeRobertsForbiddenError` | first scene read | `ConfigEntryError`, permanent until the user removes the code |
| `LukeRobertsForbiddenError` | poll | `UpdateFailed` |
| `LukeRobertsConnectionError`, or lamp not seen by any adapter | first scene read or poll | `UpdateFailedUnreachable`, logged once at info level; the library is not called while the lamp is not seen |
| other `LukeRobertsError` | first scene read or poll | `UpdateFailed`, HA retries |
| `LukeRobertsForbiddenError` | entity command | `HomeAssistantError` `security_code` |
| other `LukeRobertsError` | entity command | `HomeAssistantError` `command_failed` |
| unknown effect or option | entity command | `ServiceValidationError` `unknown_effect` |

Outside the config flow, every `LukeRobertsForbiddenError` also creates the repair issue `security_code_<entry_id>`. The next successful poll deletes it, because every poll sends a ping.

All user-facing messages are translation keys.
A new key must be added to `translations/en.json` (the source) and `translations/de.json`.

## Commands

CI (`.github/workflows/validate.yml`) runs hassfest, the HACS action, `ruff check` plus `ruff format --check`, and pytest on Python 3.14. It also runs weekly to catch HA changes.

```bash
# Tests: .venv-test/ is the dedicated, gitignored Python 3.14 test environment
python3.14 -m venv .venv-test                                    # only if it is missing
.venv-test/bin/pip install -r requirements_test.txt pytest-cov   # only if it is missing
.venv-test/bin/pytest -q
.venv-test/bin/pytest -q --cov=custom_components/luke_roberts --cov-report=term-missing

ruff check && ruff format --check
```

`venv/` is a different thing: a Home Assistant runtime environment for manual testing against real hardware.
It has no pytest, and installing `requirements_test.txt` into it would replace its Home Assistant version.
Check `venv/bin/pip list` before relying on it; when this file was written it held HA 2026.7.1 and pylukeroberts 0.7.0, older than the 0.8.0 the code needs.

```bash
# Manual run against real hardware
venv/bin/hass -c config
```

`config/custom_components` is a symlink to `../custom_components`, and `config/configuration.yaml` enables debug logging for the integration and the library.

`requirements_test.txt` pins the test harness to one HA release and lists the Bluetooth and USB component requirements by hand, because the harness does not install them.
When bumping the harness, update those pins to the versions that HA release requires.

## Testing pattern

- `tests/conftest.py` defines `FakeLamp`, a stand-in for `LuvoLamp` with `AsyncMock` methods and real scene state. The `lamp` fixture patches `custom_components.luke_roberts.LuvoLamp` and the Bluetooth lookups.
- `FakeLamp` only has the methods the integration uses today. Add an `AsyncMock` there when the integration starts calling a new library method.
- `setup_integration` sets up a config entry with the fake. Fixed entity ids: `light.luvo`, `light.luvo_uplight`, `light.luvo_downlight`, `select.luvo_scene`. Scenes: 0 Off, 1 Lesen, 2 Entspannen.
- `tests/test_config_flow.py` patches `config_flow.LuvoLamp` separately and stubs `async_setup_entry`.
- Tests assert on the library calls made (`lamp.set_brightness.assert_awaited_once_with(...)`), not on bytes.

## Version coupling and releasing

These must be kept in step by hand:

| What | Where |
|---|---|
| Library pin | `manifest.json` `requirements` and `requirements_test.txt` |
| Integration version | `manifest.json` `version`, matching git tag `vX.Y.Z` (HACS installs from tags and releases) |
| Minimum HA version | `hacs.json` `homeassistant` and the README note |
| Service UUID | literal in `manifest.json` `bluetooth` matcher, same value as `pylukeroberts.const.SERVICE_UUID` |

The code uses current HA APIs (`entry.runtime_data`, `AddConfigEntryEntitiesCallback`, translated exceptions, `type` aliases), so it needs Python 3.13+ syntax and HA 2026.4 or newer.

## Conventions

- Imports are sorted by ruff's isort with `force-sort-within-sections`; `pylukeroberts` sorts as third party alongside `homeassistant`.
- Entity names come from `translation_key`; the main light has `_attr_name = None` so it takes the device name.
- Diagnostics must not leak the Bluetooth address: extend `TO_REDACT` or the manual replacement in `diagnostics.py` when adding fields.
- Keep the README's Features, Troubleshooting and Notes sections in line with behaviour changes; they are the user documentation.
