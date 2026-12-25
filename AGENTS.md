# Luke Roberts for Home Assistant: guide for AI agents

Home Assistant custom integration (domain `luke_roberts`, installed through the Home Assistant Marketplace, formerly HACS) for Luke Roberts "Luvo" lamps.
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
  coordinator.py    LukeRobertsCoordinator: polls, runs all commands, owns the state record
  entity.py         LukeRobertsEntity base: device info, availability; scene lookup by label
  light.py          main light, uplight, downlight; unit conversions
  select.py         scene select
  button.py         next and previous scene
  diagnostics.py    redacted diagnostics dump
  const.py          DOMAIN, poll intervals; re-exports SERVICE_UUID from the library
  manifest.json     Bluetooth matcher, library pin, integration version
  translations/en.json, translations/de.json (en.json is the source)
  icons.json, brand/
tests/              pytest-homeassistant suite, library fully faked
hacs.json           Marketplace metadata and minimum HA version
config/             gitignored local HA instance for manual testing
venv/               gitignored HA runtime environment for config/
.venv-test/         gitignored test environment
```

## Lamp facts that shape the design

- The lamp accepts one BLE connection at a time, and the vendor's phone app wants that connection too.
- The lamp reports its scene list, the current scene id, and a status with brightness, color temperature and an on flag. The color of the uplight and the state of the single parts cannot be read.
- On and off are scenes: off is scene 0, on selects the lamp's default scene. The on flag is also set while only a part is lit on scene 0.
- Brightness and color changes are temporary modifications of the active scene. The lamp drops them on any scene selection, also of the active scene, and on a power cycle.
- Scene, brightness and color temperature must be sent back to back. With a pause or a read in between, the lamp sometimes ends in the default scene. `LuvoLamp.activate()` does this right, so never split it into several calls.
- Brightness 100 after dimming can switch the downlight off. The library sends 99 instead. Never use `set_relative_brightness`, which can reach 100 inside the lamp.
- "Next scene by brightness" follows the order of the app's scene list, not the brightness, and stops at both ends.
- A security code set in the vendor app makes the lamp reject every command. It cannot be sent through the API.

## Runtime flow

**Setup** (`__init__.py`).
The address from the config entry is resolved to a `BLEDevice`; if no adapter or proxy sees the lamp, setup raises `ConfigEntryNotReady` with the reason from the Bluetooth integration.
`LuvoLamp` gets a `ble_device_callback` so that every reconnect uses the best current adapter or ESPHome proxy, and a passive Bluetooth callback keeps feeding it fresh advertisements.
The coordinator is stored in `entry.runtime_data` (type alias `LukeRobertsConfigEntry`). `lamp.stop` runs on unload.

**State** (`coordinator.py`).
Coordinator data is one immutable `LukeRobertsData`:

- `lamp`: the library's `LampState` (`is_on`, `current_scene_id`, `current_scene_name`, `scenes`, `brightness` in percent, `kelvin`), always read from the lamp.
- `uplight`, `downlight`: a `PartState` with what the part was last told, or `None` when the active scene defines it.
- `scene_labels`: unique label by scene id. Equal names get the id appended.

**Polling** (`coordinator.py`).
`_async_setup` reads the scene list, then the device information. A failure of the latter is only logged at debug level.
`_async_update_data` runs every 60 s (`UPDATE_INTERVAL`) and calls `lamp.update(refresh_scenes=..., disconnect_after=True)`.
`disconnect_after=True` releases the connection immediately so the phone app can still reach the lamp.
The scene list is re-read every 30 min (`SCENE_REFRESH_INTERVAL`), and in the same poll when the current scene id is not in the list.

**Commands** (`coordinator.py`).
All lamp commands are coordinator methods; entities only convert units and call them.
Each runs inside `_command()`, which translates library errors into `HomeAssistantError` and publishes the state the library has read back, also after a failure.
A failed command does not count as a successful update. No extra poll is needed.
`PARALLEL_UPDATES = 1` on all platforms; the library also serializes internally.

**What happens to the parts:**

| Event | `uplight`, `downlight` |
|---|---|
| Any scene selection (also of the active scene), on, off, next or previous scene | both `None` |
| A poll finds another scene, on flag, brightness or color temperature than last known | both `None` |
| A poll fails | both `None`, because the lamp may have lost power |
| Uplight or downlight command | that part gets the new value, the other is unchanged |
| Main brightness | unchanged; both `None` if it switches the lamp on |
| Main color temperature | a known white part gets the new Kelvin value, a colored uplight stays |

**Availability** (`entity.py`).
Coordinator success and `bluetooth.async_address_present(..., connectable=True)` must both hold.

## Entities

One device per lamp. Unique ids are the formatted MAC, with `-<key>` appended for the non-main entities.
Model id, serial number, hardware and software version come from `lamp.device_info`. `sw_version` is `software_version` (`1.3.1`), not `firmware_version` (`0300`). Values that could not be read stay `Undefined`, so that the device registry keeps the known ones.

| Entity | Class | Unique id | State | Coordinator method |
|---|---|---|---|---|
| `light.<name>` | `LukeRobertsLight` | `<mac>` | read from the lamp | `async_turn_on`, `async_turn_off` |
| `light.<name>_uplight` | `LukeRobertsUplight` | `<mac>-uplight` | assumed | `async_set_uplight` |
| `light.<name>_downlight` | `LukeRobertsDownlight` | `<mac>-downlight` | assumed | `async_set_downlight` |
| `select.<name>_scene` | `LukeRobertsSceneSelect` | `<mac>-scene` | read from the lamp | `async_select_scene` |
| `button.<name>_next_scene`, `button.<name>_previous_scene` | `LukeRobertsSceneStepButton` | `<mac>-next_scene`, `<mac>-previous_scene` | none | `async_step_scene` |

**Main light:** on/off, brightness, color temperature, and scenes as effects. It has no color; that belongs to the uplight.
`turn_on` makes exactly one `lamp.activate(...)` call with everything requested:

1. With an effect, that scene is part of the call.
2. Without an effect, the lamp state is read first, because the lamp may have been switched off elsewhere. If the lamp is on and nothing is requested, nothing is sent.
3. If the lamp is off, a brightness alone is sent alone (the lamp comes on dimmed in the default scene). Otherwise `SCENE_DEFAULT` is added.

Brightness is never `None` while the lamp is on, because Home Assistant counts an unknown brightness as 0 and dimming by a step would switch the lamp off. A lamp that does not report it counts as 100 %.
Effects are the scene labels without the Off scene; the scene select includes Off. Labels are resolved to ids.

**Uplight and downlight** have `assumed_state = True`. A part that is `None` shows as off when the lamp is off, otherwise as unknown.
Turning a part on without arguments resends its last values, or white 3000 K at full brightness when none are known. Turning it off sends brightness 0 and keeps the values.
The uplight takes HS color or color temperature. A saturation that rounds to 0 on the wire is sent as white.

## Unit conversions

| HA value | Library call | Conversion |
|---|---|---|
| brightness 1..255 (main light) | `activate(brightness=)` in percent | `brightness_to_percent`: `max(1, round(b * 100 / 255))` |
| percent from the lamp | main light brightness | `percent_to_brightness`: 99 and 100 are both 255, because the library sends 99 for 100 |
| brightness 1..255 (uplight, downlight) | `Uplight`/`Downlight(brightness=)` | passed through, the dataclasses take raw 0..255 |
| saturation 0..100 | `Uplight(saturation=)` | `saturation_to_byte`: round to 0..255 |
| hue 0..360 | `Uplight(hue=)` | passed through |
| Kelvin | all | `clamp_kelvin` to `MIN_KELVIN`..`MAX_KELVIN` (2700..4000) |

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
| any `LukeRobertsError` | reading the device information | logged at debug level, setup continues |
| `LukeRobertsForbiddenError` | entity command | `HomeAssistantError` `security_code` |
| other `LukeRobertsError` | entity command | `HomeAssistantError` `command_failed` |
| unknown effect or option | entity command | `ServiceValidationError` `unknown_effect` |

Outside the config flow, every `LukeRobertsForbiddenError` also creates the repair issue `security_code_<entry_id>`. The next successful poll deletes it, because every poll sends a ping.

All user-facing messages are translation keys.
A new key must be added to `translations/en.json` (the source) and `translations/de.json`.

## Commands

CI (`.github/workflows/validate.yml`) runs hassfest, the HACS action, `ruff check` plus `ruff format --check`, strict mypy, and pytest on Python 3.14.
It also runs weekly, then with an extra job that tests against the newest Home Assistant release.

```bash
# Tests: .venv-test/ is the dedicated, gitignored Python 3.14 test environment
python3.14 -m venv .venv-test                                    # only if it is missing
.venv-test/bin/pip install -r requirements_test.txt              # only if it is missing
.venv-test/bin/pytest -q                                         # add "-n 4" to run in parallel
.venv-test/bin/pytest -q --cov=custom_components/luke_roberts --cov-report=term-missing

.venv-test/bin/mypy                                              # settings in pyproject.toml
ruff check && ruff format --check
```

`venv/` is a different thing: a Home Assistant runtime environment for manual testing against real hardware.
It has no pytest, and installing `requirements_test.txt` into it would replace its Home Assistant version.
Check `venv/bin/pip list` before relying on it: it must hold the Home Assistant release and the `pylukeroberts` version that `requirements_test.txt` names.

```bash
# Manual run against real hardware
venv/bin/hass -c config
```

`config/custom_components` is a symlink to `../custom_components`, and `config/configuration.yaml` enables debug logging for the integration and the library.

`requirements_test.txt` pins the official test package `pytest-homeassistant` to one HA release (same version number) and lists the requirements of the Bluetooth and USB components of that release by hand.
When bumping the package, update those pins to the versions that HA release requires. It also pins mypy.
`pytest-homeassistant-custom-component` is the abandoned predecessor; do not go back to it.

## Testing pattern

- `tests/conftest.py` defines `FakeLamp`, a stand-in for `LuvoLamp` with `AsyncMock` methods. Its attributes are the real lamp, so a test changes them to act as the phone app; its `state` changes only when the integration reads. The `lamp` fixture patches `custom_components.luke_roberts.LuvoLamp` and the Bluetooth lookups.
- `FakeLamp` only has the methods the integration uses today. Add an `AsyncMock` there when the integration starts calling a new library method.
- `setup_integration` sets up a config entry with the fake. Fixed entity ids: `light.luvo`, `light.luvo_uplight`, `light.luvo_downlight`, `select.luvo_scene`, `button.luvo_next_scene`, `button.luvo_previous_scene`. Scenes: 0 Off, 1 Lesen, 2 Entspannen.
- `poll(hass, freezer)` advances the time to the next poll.
- `tests/test_config_flow.py` patches `config_flow.LuvoLamp` separately and stubs `async_setup_entry`.
- Tests assert on the library calls made (`lamp.activate.assert_awaited_once_with(...)`), not on bytes.
- Coverage: 100 % for `config_flow.py` and `diagnostics.py`, more than 95 % for every other module.

## Version coupling and releasing

These must be kept in step by hand:

| What | Where |
|---|---|
| Library pin | `manifest.json` `requirements` and `requirements_test.txt` |
| Integration version | `manifest.json` `version`, matching git tag `vX.Y.Z` (the Marketplace installs from releases) |
| Minimum HA version | `hacs.json` `homeassistant` and the README note |
| Service UUID | literal in `manifest.json` `bluetooth` matcher, same value as `pylukeroberts.const.SERVICE_UUID` |

The code uses current HA APIs (`entry.runtime_data`, `AddConfigEntryEntitiesCallback`, translated exceptions, `type` aliases, `probatio`, `LightServiceArgument`, `UpdateFailedUnreachable`), so it needs Python 3.14 and HA 2026.12 or newer.

## Quality scale

Checked on 2026-12-26 against every rule on `https://contributors.home-assistant.io/core/quality-scale/rules/`.
Those rules are written for core. For this custom integration, the README stands in for the page on home-assistant.io, `brand/` for the brands repository, `translations/en.json` for `strings.json`, and mypy in CI for the `.strict-typing` file.
There is no `quality_scale` key in the manifest. No rule is open.

| Tier | Rule | Status | Reason or place |
|---|---|---|---|
| Bronze | action-setup | exempt | no actions of its own |
| Bronze | appropriate-polling | done | 60 s, `const.py` |
| Bronze | brands | done | `brand/` |
| Bronze | common-modules | done | `coordinator.py`, `entity.py` |
| Bronze | config-flow | done | `config_flow.py`, with `data_description` |
| Bronze | config-flow-test-coverage | done | 100 %, with recovery from every error |
| Bronze | dependency-transparency | done | `pylukeroberts`: MIT, published to PyPI from GitHub Actions on version tags |
| Bronze | docs-actions | exempt | no actions of its own |
| Bronze | docs-conditions | exempt | no conditions |
| Bronze | docs-high-level-description | done | README, introduction |
| Bronze | docs-installation-instructions | done | README, Installation and Setup |
| Bronze | docs-removal-instructions | done | README, Removal |
| Bronze | docs-triggers | exempt | no triggers |
| Bronze | entity-event-setup | exempt | entities only use the subscription of `CoordinatorEntity` |
| Bronze | entity-unique-id | done | `entity.py` |
| Bronze | has-entity-name | done | `entity.py` |
| Bronze | runtime-data | done | `__init__.py` |
| Bronze | test-before-configure | done | ping in `config_flow.py` |
| Bronze | test-before-setup | done | `__init__.py`, first refresh |
| Bronze | unique-config-entry | done | Bluetooth address as unique id |
| Silver | action-exceptions | done | `_command()` in `coordinator.py`, `scene_id_from_label` in `entity.py` |
| Silver | config-entry-unloading | done | `__init__.py` |
| Silver | docs-configuration-parameters | exempt | no options flow |
| Silver | docs-installation-parameters | done | README, Setup |
| Silver | entity-unavailable | done | `available` in `entity.py` |
| Silver | integration-owner | done | `codeowners` in `manifest.json` |
| Silver | log-when-unavailable | done | `UpdateFailedUnreachable` |
| Silver | parallel-updates | done | 1 on every platform |
| Silver | reauthentication-flow | exempt | no credentials: the lamp API cannot take the security code |
| Silver | test-coverage | done | more than 95 % for every module |
| Gold | devices | done | `entity.py` |
| Gold | diagnostics | done | `diagnostics.py`, redacted |
| Gold | discovery | done | Bluetooth matcher in `manifest.json` |
| Gold | discovery-update-info | exempt | no network information: the Bluetooth address is the identity and does not change |
| Gold | docs-data-update | done | README, Data updates |
| Gold | docs-examples | done | README, Example automations |
| Gold | docs-known-limitations | done | README, Known limitations |
| Gold | docs-supported-devices | done | README, Supported devices |
| Gold | docs-supported-functions | done | README, Entities |
| Gold | docs-troubleshooting | done | README, Troubleshooting |
| Gold | docs-use-cases | done | README, Use cases |
| Gold | dynamic-devices | exempt | one fixed device per config entry |
| Gold | entity-category | exempt | all entities are primary |
| Gold | entity-device-class | done | none fits: lights and selects have none, and no button class means a scene step |
| Gold | entity-disabled-by-default | exempt | no noisy or rarely used entities |
| Gold | entity-translations | done | `translations/`; the main light has the name of the device |
| Gold | exception-translations | done | `translations/`, section `exceptions` |
| Gold | icon-translations | done | `icons.json` |
| Gold | reconfiguration-flow | exempt | the only setting is the lamp, and another lamp is another config entry |
| Gold | repair-issues | done | security code, `coordinator.py` |
| Gold | stale-devices | exempt | one fixed device per config entry |
| Platinum | async-dependency | done | `pylukeroberts` is built on asyncio and bleak |
| Platinum | inject-websession | exempt | no HTTP |
| Platinum | strict-typing | done | strict mypy in CI, `pylukeroberts` ships `py.typed` |

## Conventions

- Imports are sorted by ruff's isort with `force-sort-within-sections`; `pylukeroberts` sorts as third party alongside `homeassistant`.
- Entity names come from `translation_key`; the main light has `_attr_name = None` so it takes the device name.
- Diagnostics must not leak the Bluetooth address or the serial number: extend `TO_REDACT` when adding fields, and pass free text such as error messages through `_without_address`.
- No `# type: ignore`, no `# noqa` and no casts to silence a checker.
- Keep the README in line with behaviour changes, above all Entities, Data updates, Known limitations and Troubleshooting; it is the user documentation. Parts that only make sense on GitHub go between the `ha-marketplace:exclude` comments.
