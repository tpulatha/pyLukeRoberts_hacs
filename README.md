# Luke Roberts for Home Assistant

[![GitHub release](https://img.shields.io/github/v/release/tpulatha/pyLukeRoberts_hacs)](https://github.com/tpulatha/pyLukeRoberts_hacs/releases)
[![Validate](https://github.com/tpulatha/pyLukeRoberts_hacs/actions/workflows/validate.yml/badge.svg)](https://github.com/tpulatha/pyLukeRoberts_hacs/actions/workflows/validate.yml)

A Home Assistant custom integration for the smart pendant lamp by [Luke Roberts](https://www.luke-roberts.com/) (Luvo / Model F). The lamp has an indirect uplight in white or color, a direct downlight in warm to neutral white, and stores its own scenes. The integration controls it locally over Bluetooth Low Energy, without a cloud, via the [pyLukeRoberts](https://github.com/tpulatha/pyLukeRoberts) library.

Requires Home Assistant 2026.12 or newer.

## Use cases

- Switch on the right scene for the time of day, for example a warm one after sunset.
- Dim the lamp when a movie starts, and bring the scene back afterwards.
- Use the uplight as a colored signal, for example when the washing machine is done, while the downlight stays white.
- Step through the scenes with any wall button that Home Assistant knows.

## Supported devices

| Lamp | Status |
|---|---|
| Luvo / Model F, model number LRF01D, software 1.3.1 | Tested |
| Other Luvo / Model F lamps | Expected to work, because they use the same Bluetooth protocol, but not tested |

Other Luke Roberts products are not supported. The model number and the software version are shown on the device page in Home Assistant.

<!-- ha-marketplace:exclude-start -->
## Installation

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=tpulatha&repository=pyLukeRoberts_hacs&category=integration)

1. Select the button above. It opens this repository in the Marketplace of your Home Assistant.
2. The repository is not part of the Marketplace catalog. Confirm that you want to add it as a custom repository. The Marketplace needs a GitHub connection for that.
3. Install **Luke Roberts**.

The HACS custom integration no longer runs on Home Assistant 2026.11 and later. The Marketplace replaces it and takes over what you installed with HACS, including this integration.

To install without the Marketplace, copy `custom_components/luke_roberts` into the `custom_components` directory of your Home Assistant configuration and restart Home Assistant.
<!-- ha-marketplace:exclude-end -->

## Setup

Before you start:

1. Home Assistant needs a Bluetooth adapter or an [ESPHome Bluetooth proxy](https://esphome.io/components/bluetooth_proxy.html) in range of the lamp. The proxy must allow active connections.
2. Remove the Bluetooth security code in the Luke Roberts app, if you have set one.
3. Close the Luke Roberts app on all phones and tablets, because the lamp accepts only one connection at a time.

A lamp in range is discovered automatically: go to **Settings > Devices & services** and confirm the discovered lamp. You can also start the setup yourself:

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=luke_roberts)

The setup asks for one thing:

- **Lamp**: the lamp to add, from the list of lamps in range that are not set up yet. The last four characters of the name are the end of the Bluetooth address, so that you can tell two lamps apart.

There are no options to configure afterwards.

## Entities

Each lamp is one device with these entities:

| Entity | What it controls | Where its state comes from |
|---|---|---|
| Light with the name of the lamp | On and off, brightness of the whole lamp, color temperature (2700 to 4000 K), scenes as effects | Read from the lamp |
| Light **Uplight** | On and off, brightness, color or color temperature (2700 to 4000 K) | Last command |
| Light **Downlight** | On and off, brightness, color temperature (2700 to 4000 K) | Last command |
| Select **Scene** | All scenes of the lamp, including *Off* | Read from the lamp |
| Buttons **Next scene** and **Previous scene** | Step through the scenes in the order of the app, stopping at both ends | |

Good to know:

- Switching the lamp on selects its default scene. Setting only a brightness while the lamp is off brings up the default scene, dimmed.
- Brightness, color and color temperature are temporary changes of the active scene. The lamp drops them when a scene is selected, also when it is the active one, and when it loses power. This is a good way to undo all changes.
- The color temperature of the main light changes the downlight and a white uplight. A colored uplight keeps its color.
- The main light also shows on when only the uplight or the downlight is lit.
- Two scenes with the same name get their number appended, for example `Reading (7)`.

## Data updates

The integration polls the lamp every 60 seconds and reads the scene, the on/off state, the brightness and the color temperature. Changes made in the app or by a light switch show up after the next poll. After a command, Home Assistant reads the state back at once.

The list of scenes is read again every 30 minutes, and at once when the lamp reports a scene that is not in the list.

The connection is released right after each poll and a few seconds after a command, so that the Luke Roberts app can still reach the lamp.

## Example automations

Reading light in the evening: a scene, with a dimmed and warm downlight.

```yaml
automation:
  - alias: "Evening reading light"
    triggers:
      - trigger: sun
        event: sunset
    actions:
      - action: light.turn_on
        target:
          entity_id: light.luvo
        data:
          effect: "Reading" # one of the lamp's scenes
      - action: light.turn_on
        target:
          entity_id: light.luvo_downlight
        data:
          color_temp_kelvin: 2700
          brightness_pct: 40
```

Green uplight when the washing machine is done.

```yaml
automation:
  - alias: "Washing machine done"
    triggers:
      - trigger: state
        entity_id: binary_sensor.washing_machine
        from: "on"
        to: "off"
    actions:
      - action: light.turn_on
        target:
          entity_id: light.luvo_uplight
        data:
          hs_color: [120, 100]
          brightness_pct: 100
```

## Known limitations

- **One connection at a time.** While the Luke Roberts app is connected, Home Assistant cannot reach the lamp, and the other way round.
- **No security code.** The integration cannot send the Bluetooth security code, so a lamp that has one rejects all commands.
- **Uplight and downlight cannot be read.** Their state is what Home Assistant last sent. It is unknown while the scene defines them, and changes made in the app are not visible.
- **No transitions and no flash.** The lamp has no fade command for its API, and a timed change would discard the brightness and colors that were set before.
- **100 % is sent as 99 %.** Going from a dimmed lamp to 100 % can switch the downlight off, which is a fault of the lamp. Home Assistant shows full brightness for both.
- **No cloud fallback.** The lamp must be in range of a Bluetooth adapter or proxy.
- **Scenes cannot be edited.** Use the Luke Roberts app for that.

## Troubleshooting

### The lamp is not discovered, or it is unavailable

Close the Luke Roberts app on all phones and tablets, or move it to the background. It holds connections to all lamps in range while it is open. If that does not help, check that the lamp has power and is in range of a Bluetooth adapter or proxy. The error message of the integration contains the reason that Home Assistant knows.

### The lamp rejects all commands

A Bluetooth security code is set in the Luke Roberts app. The setup shows an error in this case. If the code is set later, an issue appears under **Settings > System > Repairs**. Remove the code in the app, close the app, and reload the integration.

### A new scene is missing

The scene list is read every 30 minutes. Reload the integration, or select the new scene once in the app and close it, to see the scene sooner.

### Uplight or downlight show an unknown state

This is intended. After a scene change the scene defines both parts, and the lamp cannot report what they do.

### Debug logging

Go to **Settings > Devices & services > Luke Roberts**, open the menu and select **Enable debug logging**. Reproduce the problem, then disable debug logging. Home Assistant downloads a log that includes the Bluetooth commands sent by the `pylukeroberts` library. Attach it to a [GitHub issue](https://github.com/tpulatha/pyLukeRoberts_hacs/issues), together with the diagnostics from the same menu. The diagnostics do not contain the Bluetooth address or the serial number of the lamp; the log contains the address.

## Removal

1. Go to **Settings > Devices & services > Luke Roberts**.
2. Open the menu of the lamp and select **Delete**. Repeat this for every lamp.
3. Remove **Luke Roberts** in **Settings > Marketplace**, or delete the folder `custom_components/luke_roberts` if you copied it by hand. Then restart Home Assistant.

Nothing remains on the lamp. It keeps its scenes, and the app works as before.

## Development

```bash
python3.14 -m venv .venv-test
.venv-test/bin/pip install -r requirements_test.txt
.venv-test/bin/pytest -q
.venv-test/bin/mypy
```

Architecture, conventions and the coupling to the `pylukeroberts` library are described in [AGENTS.md](AGENTS.md), written for AI coding agents and useful for human contributors too.
