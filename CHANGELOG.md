# Changelog

## [2.0.0]

Complete rewrite. Renamed from `helix_modem_stats` to `rdkb-modem-exporter`.

### Breaking
* **Metric prefix is now `rdkb_modem_`** (was `helix_modem_`). Update dashboards and alerts;
  new ones ship in `charts/rdkb-modem-exporter` and `deploy/`.
* **MQTT is off unless `MQTT_HOST` is set.**
* The database file is `modem.db` in `DATA_DIR`.
* Poll interval below 60 s is clamped to 60 with a warning.
* The Python module and console script are `rdkb_modem_exporter` / `rdkb-modem-exporter`; the
  1.x `helix_scraper.py` and `mqtt_publisher.py` are gone.
* Home Assistant: topics, `DEVICE_NAME` default and `unique_id`s are unchanged. State topics are
  no longer retained (`expire_after` is set instead).

### Added
* Tolerant parser (row-based, malformed-HTML safe), model and firmware in `info`.
* Session reuse, per-poll mode, optional keep-alive, request gap, jitter, exponential backoff,
  circuit breaker, login rate limit, request-duration histogram.
* SQLite history, web UI with uPlot charts, JSON API, `/healthz`, `/readyz`.
* `once`, `capture` (sanitizing), `healthcheck` subcommands.
* Hardened image (non-root, read-only), Helm chart, kustomize manifests, alert rules, Grafana dashboard.
