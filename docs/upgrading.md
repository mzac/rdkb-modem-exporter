# Upgrading from 1.x (`helix_modem_stats`)

2.0 is a rewrite. Home Assistant keeps every 1.x entity and its history: the discovery topics,
`unique_id`s, state topic names, JSON keys, MQTT client id and device `identifiers` are the same
(checked by a golden test against the 1.x publisher).

## Docker Compose

1. Stop the old container: `docker compose down` in the 1.x directory (service `helix-modem-stats`).
2. Get the new `compose.yml` and `.env.example` from this repository (2.x does not build locally;
   it pulls `ghcr.io/mzac/rdkb-modem-exporter:2`).
3. Create `.env` from `.env.example` and carry over your values:

   | 1.x | 2.x |
   |---|---|
   | `MODEM_HOST=10.0.0.1` | `MODEM_URL=http://10.0.0.1` (`MODEM_HOST` still works) |
   | `MODEM_USERNAME`, `MODEM_PASSWORD` | same |
   | `MQTT_HOST` (default `localhost`) | **must be set** to enable MQTT (no default) |
   | `MQTT_PORT`, `MQTT_USERNAME`, `MQTT_PASSWORD` | same |
   | `POLL_INTERVAL` (default 300) | default 120, minimum 60; set 300 to keep the old rate |
   | `DEVICE_NAME=helix_modem` | same; keep it, it is the topic and unique-id stem |
   | `--password`, `--host` flags | removed: environment variables only |

   Put the password in single quotes if it contains `$`.
4. `docker compose up -d`, then open <http://localhost:8080>.

The 1.x compose health check fetched the modem's page every 60 s; 2.x checks only the app.

## Home Assistant

Nothing to do. After the first good poll the exporter re-sends discovery:

* The device title becomes the modem's vendor and model (e.g. `Technicolor CGM4331COM (XB7)`).
  Entity ids do not change (Home Assistant keys them on `unique_id`). To keep the old title set
  `MQTT_DEVICE_LABEL="Videotron Helix Modem"`.
* Values the modem does not give are `unknown` instead of `0`; while the exporter or the modem is
  down, entities become `unavailable` (`expire_after`) instead of freezing.
* `Total Uncorrectable / Correctable Codewords` drop once: 1.x counted the primary channel's
  duplicated counters twice (see the CHANGELOG). With `state_class: total_increasing`, Home
  Assistant treats the drop as a counter reset; long-term statistics stay consistent.
* New entities appear (uptime, channel counts, 1 h errors, signal quality, *Modem Reachable*).

## Prometheus

1.x had no metrics; add a scrape job (see the README) and, if you like, the alert rules and the
Grafana dashboard.

## From 2.0.x to 2.1

* The history database is migrated in place on first start (schema 1 to 2; all rows are kept).
  **2.0.x treats a newer schema as corrupt**: going back to 2.0.x moves the file aside as
  `modem.db.corrupt-<time>` and starts a fresh history (copy `modem.db` first if you may go back).
* The uncorrectable-codeword ratio is `good` below 1e-6 (it was `marginal` for a single codeword):
  the Home Assistant `Signal Quality` sensor and the UI header colour now stay `good` on a healthy modem.
* Every Home Assistant entity and `unique_id` from 1.x and 2.0 is unchanged.
