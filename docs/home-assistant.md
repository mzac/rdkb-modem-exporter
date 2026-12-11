# Home Assistant

Set `MQTT_HOST` (plus `MQTT_USERNAME` / `MQTT_PASSWORD` if the broker needs them; `MQTT_TLS=true`
for TLS) and the exporter publishes MQTT discovery under `MQTT_DISCOVERY_PREFIX` (default
`homeassistant`). Home Assistant's MQTT integration must be set up; nothing else is needed.

## The device

One device with `identifiers: ["helix_modem"]` (the `DEVICE_NAME`). Its title, manufacturer, model
and software version come from the modem's own page, e.g. *Technicolor CGM4331COM (XB7)*,
firmware `Prod_24.2_PD`. `MQTT_DEVICE_LABEL` overrides the title only. Discovery is sent after the
first good poll (the title needs the page), again when the modem identity or the channel set
changes, and whenever Home Assistant restarts (its `homeassistant/status` birth message).

`DEVICE_NAME` is **not** a display name: it is the topic prefix and the `unique_id` stem. Keep the
default `helix_modem` if you used 1.x, or your entities would be recreated without history.

## Topics

| Topic | Retained | Content |
|---|---|---|
| `helix_modem/availability` | yes | `online` / `offline` (MQTT last will) |
| `helix_modem/status` | yes | `{"reachable": bool, "reason": "...", "last_success": "ISO time"}` |
| `helix_modem/state` | no | summary values (below) |
| `helix_modem/channels` | no | per-channel SNR / power (`ds_<id>_snr`, `ds_<id>_power`, `us_<id>_power`) |

State topics are not retained and every sensor has `expire_after` (3 x `POLL_INTERVAL`), so a dead
exporter or modem shows `unavailable` instead of frozen numbers. The 1.x retained state topics are
cleared once at start.

## Entities

From 1.x (same `unique_id`s, names and JSON keys):

| unique_id | Name | Unit |
|---|---|---|
| `helix_modem_internet_status` | Internet Status | |
| `helix_modem_uptime` | System Uptime | text |
| `helix_modem_wan_ip` | WAN IP (removed when `EXPOSE_WAN_IP=false`) | |
| `helix_modem_ds_snr_min` / `_max` / `_avg` | DS SNR Min / Max / Avg | dB |
| `helix_modem_ds_power_min` / `_max` | DS Power Min / Max | dBmV |
| `helix_modem_us_power_min` / `_max` / `_avg` | US Power Min / Max / Avg | dBmV |
| `helix_modem_uncorrectable` | Total Uncorrectable Codewords | count |
| `helix_modem_correctable` | Total Correctable Codewords | count |

New in 2.0:

| unique_id | Name |
|---|---|
| `helix_modem_uptime_seconds` | Uptime (duration, s) |
| `helix_modem_ds_channels_locked`, `helix_modem_ds_channels` | DS Channels Locked / DS Channels |
| `helix_modem_us_channels_locked`, `helix_modem_us_channels` | US Channels Locked / US Channels |
| `helix_modem_ds_power_avg` | DS Power Avg |
| `helix_modem_uncorrectable_1h`, `helix_modem_correctable_1h` | Codewords in the last hour (history on) |
| `helix_modem_signal_quality` | Signal Quality (`good` / `marginal` / `bad`) |
| `helix_modem_modem_reachable` | Modem Reachable (binary sensor, connectivity) |

Per-channel sensors (`helix_modem_ds<id>_snr`, `helix_modem_ds<id>_power`,
`helix_modem_us<id>_power`): `MQTT_PER_CHANNEL=legacy` (default, as 1.x) = the first 4 downstream
channels in page order + every upstream channel; `all`; `none`. Sensors of channels that disappear
are removed from Home Assistant.

## Blueprints

Automation blueprints for the common alerts live in
[`blueprints/automation/rdkb_modem_exporter/`](../blueprints/automation/rdkb_modem_exporter). Import
one, then pick the modem's entities (the pickers only list MQTT entities; each input says which
entity by its default name) and what should deliver the message: the *Notification* input takes any
action (for example your phone's notify action) and the message is available there as `{{ message }}`
with `{{ title }}`.

| Blueprint | Import |
|---|---|
| Internet down (and recovered) | [![Open your Home Assistant instance and show the blueprint import dialog with this blueprint.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Fmzac%2Frdkb-modem-exporter%2Fmain%2Fblueprints%2Fautomation%2Frdkb_modem_exporter%2Finternet_down.yaml) |
| Modem restarted | [![Open your Home Assistant instance and show the blueprint import dialog with this blueprint.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Fmzac%2Frdkb-modem-exporter%2Fmain%2Fblueprints%2Fautomation%2Frdkb_modem_exporter%2Fmodem_restarted.yaml) |
| Signal quality degraded or critical | [![Open your Home Assistant instance and show the blueprint import dialog with this blueprint.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Fmzac%2Frdkb-modem-exporter%2Fmain%2Fblueprints%2Fautomation%2Frdkb_modem_exporter%2Fsignal_quality.yaml) |
| Burst of uncorrectable errors | [![Open your Home Assistant instance and show the blueprint import dialog with this blueprint.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Fmzac%2Frdkb-modem-exporter%2Fmain%2Fblueprints%2Fautomation%2Frdkb_modem_exporter%2Funcorrectable_burst.yaml) |
| Lost lock or not registered | [![Open your Home Assistant instance and show the blueprint import dialog with this blueprint.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Fmzac%2Frdkb-modem-exporter%2Fmain%2Fblueprints%2Fautomation%2Frdkb_modem_exporter%2Flost_lock.yaml) |
| Daily or weekly summary | [![Open your Home Assistant instance and show the blueprint import dialog with this blueprint.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Fmzac%2Frdkb-modem-exporter%2Fmain%2Fblueprints%2Fautomation%2Frdkb_modem_exporter%2Fsummary.yaml) |

| Blueprint | What it does |
|---|---|
| `internet_down.yaml` | Internet down for N minutes, optionally "back" (short blips are not reported) |
| `modem_restarted.yaml` | The **Last Restart** time changed |
| `signal_quality.yaml` | **Signal Quality** marginal or bad for N minutes, optionally good again, with the numbers |
| `uncorrectable_burst.yaml` | More than N uncorrectable codewords in the last hour (needs history on) |
| `lost_lock.yaml` | Not **Registered**, or fewer channels locked than present, for N minutes |
| `summary.yaml` | A daily or weekly summary at a time you choose |

Examples to copy: [`examples/home-assistant/dashboard.yaml`](../examples/home-assistant/dashboard.yaml)
(entities, gauge and history-graph cards using the same reference bands as the UI) and
[`automations.yaml`](../examples/home-assistant/automations.yaml) (the same alerts without blueprints).
Their entity ids use the generic prefix `cable_modem`; replace it with your device's.

The exporter's [Diagnosis](diagnosis.md) is not published to Home Assistant.

## Upgrading from 1.x

Nothing to do: entities, entity ids and history are kept. What you will notice:

* the device title is now read from the modem (`MQTT_DEVICE_LABEL="Videotron Helix Modem"` keeps the old one);
* values the modem does not give are `unknown`, not `0`; during outages entities are `unavailable`;
* the codeword totals drop once (1.x counted the primary channel's duplicated counters twice);
* the new entities above appear.

## Examples

Dashboard card:

```yaml
type: entities
title: Cable modem
entities:
  - binary_sensor.helix_modem_modem_reachable
  - sensor.helix_modem_signal_quality
  - sensor.helix_modem_ds_snr_min
  - sensor.helix_modem_ds_power_min
  - sensor.helix_modem_ds_power_max
  - sensor.helix_modem_us_power_max
  - sensor.helix_modem_uncorrectable_codewords_1_h
```

Entity ids depend on your install: check them under Settings > Devices > the modem.

Automation: notify when the signal turns bad for 15 minutes.

```yaml
alias: Cable modem signal bad
triggers:
  - trigger: state
    entity_id: sensor.helix_modem_signal_quality
    to: bad
    for: "00:15:00"
actions:
  - action: notify.notify
    data:
      message: >-
        Cable modem signal is bad: DS SNR min {{ states('sensor.helix_modem_ds_snr_min') }} dB,
        US power max {{ states('sensor.helix_modem_us_power_max') }} dBmV.
