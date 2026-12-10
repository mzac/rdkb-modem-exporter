# Home Assistant

Set `MQTT_HOST` (and credentials) and the exporter publishes MQTT discovery to
`<MQTT_DISCOVERY_PREFIX>/...`. The device is `helix_modem` ("Videotron Helix Modem").

Topics (prefix = `DEVICE_NAME`, default `helix_modem`):

| Topic | Retained | Content |
|---|---|---|
| `helix_modem/availability` | yes | `online` / `offline` (last will) |
| `helix_modem/status` | yes | reachability, last poll, reason, last success |
| `helix_modem/state` | no | summary values (SNR, power, errors, uptime, ...) |
| `helix_modem/channels` | no | per-channel SNR / power |

State topics are **not retained** and every entity has `expire_after`, so a dead exporter shows
`unavailable` rather than stale numbers. The 1.x retained state topics are cleared once at start.
Home Assistant's `homeassistant/status` birth message triggers a re-send of discovery.

Entities from 1.x keep their `unique_id`s, topics and value keys (golden-tested). New entities:
uptime seconds, channel counts, DS power average, 1 h error counts, signal quality, and a
`modem_reachable` binary sensor. `MQTT_PER_CHANNEL` controls per-channel entities.
