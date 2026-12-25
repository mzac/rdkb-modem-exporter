# Changelog

All notable changes. Versions follow [Semantic Versioning](https://semver.org/).

## [2.2.2] - 2026-12-25

Maintenance release: dependencies only, no new features, no configuration changes.

### Changed
* The image runs on Python 3.15 (was 3.13), with the current Debian base image; CI runs the tests
  on 3.15 too. Python 3.11 or newer still works when you install it yourself.
* prometheus-client 0.27.0 (was 0.26.0).
* Documentation: Home Assistant "add-ons" are now called "Apps", and the app repository is
  [mzac/ha-apps](https://github.com/mzac/ha-apps) (was `ha-addons`; the old address redirects).

## [2.2.1] - 2026-12-11

### Added
* Home Assistant add-on: options `mqtt_tls`, `mqtt_tls_insecure` and `mqtt_discovery_prefix`
  (mapped to `MQTT_TLS`, `MQTT_TLS_INSECURE`, `MQTT_DISCOVERY_PREFIX`), so EMQX and other brokers
  that the Supervisor does not know can be set up completely from the Configuration tab.
* Add-on documentation: "Using EMQX (or another broker)" (host name pattern, ports, credentials).

### Fixed
* **MQTT client id collision.** The client id was derived from `DEVICE_NAME` alone, so two copies
  with the same device id (the add-on and a Kubernetes deployment, say) used the same id; the broker
  (EMQX) took the session over and both were dropped and reconnected every second, republishing
  discovery each time. The client id is now `rdkb-<device id>-<6 hex>` (at most 23 characters, the
  MQTT 3.1.1 minimum every broker accepts): the suffix is random, stored in `DATA_DIR/mqtt_client_id`
  (or derived from the host name without a data directory), stable across restarts. If a broker
  still drops the connection right after connecting three times in a minute, one warning says another
  client probably uses the same client id / device id (set a different `DEVICE_NAME`), and the
  reconnect delay grows (2 s up to 120 s) instead of staying at 1 s. The old fixed id was
  `<device id>_publisher`; nothing keyed on it (discovery, state topics and unique ids are unchanged).

* **First values lost on a new Home Assistant device.** The (non-retained) state was published
  milliseconds after the discovery config, before Home Assistant had created the entities and
  subscribed, so they stayed empty until the next poll. The last state and channels are now sent
  once more about 4 s after every discovery send (on a timer; the poll loop is not blocked), which
  also covers Home Assistant's birth message (`<discovery prefix>/status` = `online`: discovery
  again, then the state). State stays non-retained on purpose: a retained value would outlive the
  exporter and show stale numbers, while the retained availability topic marks the entities
  unavailable; Home Assistant's MQTT documentation asks for the state to be republished after a
  config, not for it to be retained.

### Changed
* When the Supervisor has no MQTT service, the add-on log now shows its message next to the status
  code and says what to do (set `mqtt_host`, `mqtt_username`, `mqtt_password`: only the Mosquitto
  add-on registers a broker with the Supervisor; EMQX and external brokers do not).
* Add-on option labels: `device_name` is "Device id (MQTT topics + entity ids)" and `device_label`
  "Display name (cosmetic)", so the two are no longer confused. The option keys are unchanged.

## [2.2.0] - 2026-12-11

### Added
* **Home Assistant add-on** (repository [`mzac/ha-addons`](https://github.com/mzac/ha-addons), same
  image). Add-on mode is detected from `SUPERVISOR_TOKEN` + `/data/options.json` (or
  `ADDON_MODE=true|false`): the add-on options become the usual environment variables (an
  explicit variable wins, the normal validation applies, the password is never logged); with no
  `MQTT_HOST` the exporter asks the Supervisor's `GET /services/mqtt` for the broker and runs
  without MQTT, with a log line, when there is none.
* **Ingress listener** (`INGRESS_PORT`, `INGRESS_ALLOWED`): the web UI behind Home Assistant's
  ingress proxy. It answers only the Supervisor's address (403 for anyone else), skips the Basic
  login (Home Assistant has already authenticated the user; the main port keeps it), and the page
  may be framed by Home Assistant (`frame-ancestors 'self'` on that port only). The UI already used
  only relative URLs; a test and `scripts/ui_check.py` (browser run behind a prefix proxy) keep it so.
* `METRICS_ONLY`: a listener that answers only `/metrics`, `/healthz`, `/readyz` (the add-on's
  optional published port 8080).
* `rdkb-modem-exporter demo --ingress-port` for testing the UI behind a path prefix.
* Image labels `io.hass.type`, `io.hass.version`, `io.hass.arch` (the architecture label is set per
  platform of the multi-arch image); `scripts/check-sync.sh` checks the version label.

### Changed
* The image no longer has `USER 10001` baked in: when started as root (the add-on case, where `/data`
  belongs to root) it hands `/data` to uid 10001 and drops to it before anything else; without the
  capabilities it keeps running as it is and logs a warning. Kubernetes (`runAsUser`) and the
  compose file (`user`) already run as 10001; for `docker run` add `--user 10001:10001`.

## [2.1.0] - 2026-12-11

### Added
* **Optional web UI login**: `WEB_USERNAME` + `WEB_PASSWORD` (or `WEB_PASSWORD_FILE`) turn on HTTP
  Basic auth for the UI and `/api/*`. `/healthz` and `/readyz` stay open; `/metrics` is open unless
  `WEB_AUTH_METRICS=true`. Constant-time comparison, failed attempts slowed per client, password
  masked everywhere. Only one of the two variables set is a start-up error. Chart: `web.auth.*`
  values, Secret key `WEB_PASSWORD`, scrape `basicAuth` wired for ServiceMonitor / VMServiceScrape.
* **`rdkb-modem-exporter demo`**: the real UI on seeded synthetic data (10 days of history, no modem
  contacted), and `scripts/screenshots.py` to regenerate the README screenshots.

* **Signal path scene** on the Overview: one illustrated, live SVG instead of five text boxes. The
  cable carries one strand per channel (colour = health, thick = OFDM/OFDMA, `P` = primary, dashed
  red = not locked) with moving dots for the direction; the modem shows four lights and the seven
  registration steps drawn from the data; the Ethernet ports show link and speed; the exporter fans
  out to Prometheus, Home Assistant, History and the page itself. Faults are shown where they are
  (lost lock, not registered, modem not answering, stale data). Tooltips on hover and keyboard focus,
  click to drill down, a vertical layout on phones, no animation with `prefers-reduced-motion` or
  while the tab is hidden. The Overview cards, gauges, spectrum and the tab bar follow the same look.
* **Rear panel** card on the Overview: a stylised drawing (our own, not a picture of a device) of the
  ports on the back, lit from the same data: Ethernet ports with link and speed, the cable connector
  with a ring in the colour of the signal health. The XB7 (CGM4331COM / XB7-T) is drawn as the upright
  tower it is, seen from behind: a pairing button (a passive drawing, never a control), two idle
  telephone jacks, the 2 x 2 Ethernet block with port 4 marked multi-gigabit, then the cable connector
  and the power jack; the layout is confirmed for this model. Every other model gets a generic
  horizontal panel from the reported port count. The card sits beside the Network card (and stacks
  below it on a phone).
* Icons: path data of 31 Material Design Icons (Pictogrammers, Apache 2.0) in `static/icons.js`;
  see `THIRD-PARTY-NOTICES.md`. Still no font, CDN or inline style: the CSP is unchanged.

* **Diagnosis**: a "Diagnosis" card on the Overview and `GET /api/v1/diagnosis`. A table of 19 rules
  (power high / low, low SNR on all channels or a subset such as LTE ingress at 600 to 700 MHz,
  uncorrectables with good or poor levels, bursts, intermittent lock loss with a time-of-day pattern,
  restarts and firmware changes, not registered, Internet down, partial channel loss, level jumps,
  and exporter-side problems such as an unreachable modem) gives possible causes (most likely first),
  what to check, the evidence numbers and an "If you call your ISP, tell them..." checklist with a
  Copy button. Uses the same reference bands as the gauges. Not published to Home Assistant.
  [docs/diagnosis.md](docs/diagnosis.md). Demo scenario `ingress`.
* **Network card and addressing information**: the Overview has a "Network" card (IPv4 and IPv6
  sections, gateway, DNS, DHCP state and lease countdowns, the bridge / router badge, copy buttons,
  and in router mode the LAN gateway, mask and DHCP server), a full table on the System tab, a short
  address line in the signal-path tooltips, and the Internet key figure shows the masked WAN address
  with a "details" link. Parsed from pages already read: the stats page (WAN IPv4 / IPv6, gateways,
  DNS v4 / v6, delegated prefix, link-local, DHCPv4 / DHCPv6 client and lease, and the cable-modem
  and phone-adapter blocks only when they carry data) and the connection-status page (LAN side, WAN
  summary). Every address is validated with `ipaddress`; blank or malformed is `null`.
  API: `modem.network` in `/api/v1/current` (`modem.wan_ipv4` is kept).
  **Privacy**: addresses are **masked by default** in the UI (`203.0.•••.••`); click or press Enter
  on one to show it, or use the "Addresses hidden" switch (remembered in the browser) so a screenshot
  is safe to share. `EXPOSE_WAN_IP=false` now means "show public addresses": the parser keeps none of
  them and the API, UI and MQTT carry none. Addresses are never metric labels and there are no new
  Home Assistant entities.
* **Key figures first**: the summary cards (Internet, uptime, codewords, memory, lease, poller) moved
  from the bottom of the Overview to a strip right under the status sentence: one row on desktop,
  two columns on a phone.
* **Home Assistant blueprints** (`blueprints/automation/rdkb_modem_exporter/`): Internet down (and
  recovered), modem restarted, signal quality degraded or critical, burst of uncorrectable errors,
  lost lock / not registered, daily or weekly summary; Import Blueprint buttons in the README and
  [docs/home-assistant.md](docs/home-assistant.md), an example dashboard and plain automations in
  `examples/home-assistant/`. CI runs yamllint on them and a test checks that every entity they or
  the examples name exists in the default MQTT discovery.

### Fixed
* Spectrum: the y axis showed only its top label.

### Added (data)
* Fields read from the status page that is fetched anyway (no extra request): the seven registration
  steps, primary downstream channel, DHCP lease remaining, bridge mode, a stabilised boot time.
  New metrics `rdkb_modem_boot_timestamp_seconds`, `_reboots_total`, `_cm_registered`,
  `_cm_init_step_complete{step}`, `_primary_downstream_channel`, `_dhcp_lease_remaining_seconds`,
  `_bridge_mode`, `_events_total{kind,severity}`; alert `RdkbModemNotRegistered`.
* Events have a severity, a source and an incident id (all events of one poll share it) and a human
  `title`; new derived kinds: `registration_changed`, `primary_channel_changed`, `firmware_changed`,
  `signal_band_changed` (must hold for 2 polls), `power_jump` (>= 3 dB between polls), `uncorrectable_burst`
  (+ `_end` after 3 clean polls), `lease_renewed`, `bridge_mode_changed`. `GET /api/v1/events?range=<s>`.
  The history database moves to schema 2 on first start (rows are kept; **a downgrade to 2.0.x moves
  the file aside as `modem.db.corrupt-*` and starts a fresh history**).

### Added (extended pages)
* `EXTENDED_STATS` (default on): three more read-only pages (`connection_status`, `hardware`, `lan`)
  are read from a queue, **at most one extra request per poll cycle** and never after a failed,
  slow or login poll, with the circuit open or within 30 s of the next poll. They never log in and
  never fail a poll; a 401/403/404 is `access_denied` and retried daily. Only allowlisted numbers
  are read (memory, port link/speed, client count): no MACs, names, SSIDs or serials.
  `EXTENDED_INTERVAL` (600 s), `EXTENDED_PAGES`. `current.extended` and `current.pages` in the API.
  Not done in 2.1.0: a System tab and stored history of these values.

### Changed
* Web login hardening: after 5 wrong attempts an address is answered `429` + `Retry-After` at once
  (also for the right password) until 60 s after its last failure; at most 16 requests sleep at once;
  IPv6 clients are tracked by /64; the tracking table evicts the oldest entry instead of forgetting all.
* **The uncorrectable-codeword ratio has a floor: it is `good` below 1e-6** (marginal from 1e-6, bad
  from 1e-4). Before, a single uncorrectable codeword made the band `marginal`, so a healthy modem
  showed a permanent yellow status. This changes what the Home Assistant "Signal Quality" sensor and
  `worst_band` report on such modems (they now say `good`), and the UI header pill and node colours.
* `/api/v1/thresholds` carries the numbers behind the bands (`bands`); the charts read them instead of
  keeping a copy.

### Fixed
* UI: the history charts could overlap on wide screens (a wide uPlot legend stretched the grid
  track). Each chart is now sized from its own container, x-axis ticks fit the range, and the
  per-chart legends of the 18-channel charts are replaced by one shared channel picker and a hover
  tooltip. A y-axis label no longer collides with long tick values.

## [2.0.0] - 2026-12-10

Complete rewrite. The project is renamed from `helix_modem_stats` to **`rdkb-modem-exporter`**
(the GitHub repository redirects). Upgrade steps: [docs/upgrading.md](docs/upgrading.md).

### Breaking
* **MQTT is off unless `MQTT_HOST` is set.** 1.x always published and defaulted `MQTT_HOST` to
  `localhost`.
* **Default `POLL_INTERVAL` is 120 s** (1.x: 300). Values below 60 are raised to 60 with a warning.
  Set `POLL_INTERVAL=300` to keep the old load on the modem.
* **Command-line flags `--password` / `--host` are gone**: configuration is by environment variables
  only (`MODEM_PASSWORD` or `MODEM_PASSWORD_FILE`), so no password appears in a process list.
  `MODEM_HOST` still works as a fallback for `MODEM_URL`.
* **Docker:** 1.x built the image locally (`build: .`, service `helix-modem-stats`). 2.x pulls
  `ghcr.io/mzac/rdkb-modem-exporter`; the new `compose.yml` replaces the old one.
* **Unknown values are `null`, not 0** (MQTT state, API). Home Assistant shows them as unknown
  instead of a false 0.
* **The primary downstream channel has no codeword counters** on CGM4331COM Prod_24.2_PD: the
  firmware repeats another channel's counters in its column, which 1.x added twice to the totals.
  `total_uncorrectable` / `total_correctable` are therefore lower (and correct).
* Home Assistant state topics are no longer retained; every entity has `expire_after`. The 1.x
  retained state topics are cleared once at start.
* The 1.x scripts `helix_scraper.py` and `mqtt_publisher.py` are replaced by the
  `rdkb-modem-exporter` command (Python package `rdkb_modem_exporter`).
* Home Assistant device title: now read from the modem (e.g. `Technicolor CGM4331COM (XB7)`);
  set `MQTT_DEVICE_LABEL="Videotron Helix Modem"` to keep the 1.x title. Entity ids, unique ids and
  history are unchanged.

### Added
* **Prometheus metrics** (`/metrics`, prefix `rdkb_modem_`; 1.x had none), alert rules for
  Prometheus / VictoriaMetrics and a Grafana dashboard.
* Web UI with history charts (uPlot, SQLite history), JSON API, `/healthz`, `/readyz`.
* Tolerant parser (row-based, malformed-HTML safe; vendor, model, product type, firmware),
  32-bit counter wrap handling, detection of the firmware's duplicated error counters.
* Gentle polling: session reuse (one login per run), login rate limit, request gap, jitter,
  exponential backoff with a slow-poll breaker, rejected-login backoff, request-duration histogram.
* Home Assistant: new sensors (uptime, channel counts, 1 h error counts, signal quality,
  *Modem Reachable*), per-channel sensors (`MQTT_PER_CHANNEL`), device info from the modem.
* `once`, `capture` (allow-list sanitizer) and `healthcheck` subcommands.
* Hardened multi-arch image (non-root, read-only), Helm chart (OCI), kustomize manifests,
  build provenance attestations, SBOM.
