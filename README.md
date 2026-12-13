# rdkb-modem-exporter

[![CI](https://github.com/mzac/rdkb-modem-exporter/actions/workflows/ci.yml/badge.svg)](https://github.com/mzac/rdkb-modem-exporter/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/mzac/rdkb-modem-exporter)](https://github.com/mzac/rdkb-modem-exporter/releases)
[![Image](https://img.shields.io/badge/image-ghcr.io%2Fmzac%2Frdkb--modem--exporter-blue)](https://github.com/mzac/rdkb-modem-exporter/pkgs/container/rdkb-modem-exporter)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Prometheus exporter, live web UI and Home Assistant (MQTT) bridge for **RDK-B cable gateways**:
the Xfinity / Rogers / Cox / Shaw / Videotron XB6, XB7 and XB8 (Technicolor and
Arris-CommScope). It logs in to the gateway's local admin page, reads the DOCSIS channel tables
(power, SNR/MER, lock state, codeword errors) and serves them as Prometheus metrics, a JSON API,
a small web UI with history charts, and Home Assistant MQTT discovery.

![Overview: the signal path from the provider through the modem to your network, and from the exporter to its outputs](docs/images/overview-dark.png)

Formerly **`helix_modem_stats`** (1.x, Home Assistant only). The old repository name redirects
here. 1.x never published an image, so there is nothing to deprecate; Home Assistant entities
keep their ids and history. Upgrading: [docs/upgrading.md](docs/upgrading.md).

* One small container (Python, non-root, read-only), one request to the modem at a time, one admin session.
* `/metrics` for Prometheus / VictoriaMetrics, alert rules and a Grafana dashboard included.
* Web UI: current levels colour-coded against common DOCSIS guidance, 1 h to 30 d history, events.
* Home Assistant via MQTT discovery, compatible with 1.x entities.
* Helm chart (OCI), kustomize manifests, Docker Compose. Images for amd64 and arm64.

## Screenshots

Generated from synthetic demo data (`rdkb-modem-exporter demo`), not a real modem:
`python scripts/screenshots.py` redraws them. Try the other states with
`rdkb-modem-exporter demo --scenario degraded|outage|first-poll|router|unknown|ingress`.

The Overview draws the whole path as one live picture: one strand per channel in the cable (colour
= health, thick = OFDM, moving dots = direction), the modem with lights taken from the data, the
Ethernet ports, and where the readings go. A fault shows where it is: a red dashed strand is a
channel that lost lock, a red link under the modem means the exporter cannot read it.

| | |
|---|---|
| ![Overview, light](docs/images/overview-light.png) | ![Modem not answering](docs/images/overview-outage.png) |
| ![Rear panel: the ports on the back, lit from the data](docs/images/rear-panel.png) | ![Phone](docs/images/phone.png) |
| ![Channels](docs/images/channels.png) | ![History](docs/images/history.png) |
| ![Events](docs/images/events.png) | ![Signal levels](docs/images/signal-levels.png) |

The **Network card** (right under the signal path) lists what the modem says about its addresses:
IPv4 and IPv6 with gateway, DNS, DHCP state and lease countdowns, the bridge / router badge, and, in
router mode, the LAN gateway and DHCP server. Addresses are **masked by default** (`203.0.•••.••`) so
a screenshot is safe: click or press Enter on one to show it, or use the "Addresses hidden" switch
(remembered in this browser). The copy buttons copy the real value. The System tab has the full table
and `GET /api/v1/current` carries it as `modem.network` (the WAN netmask is not shown by any page of
the firmware tested, so `subnet_mask` is always `null`; the LAN DHCP pool is on a page the exporter
does not read, `dhcp_pool` is `null`). `EXPOSE_WAN_IP=false` removes the public addresses everywhere.

![Network card (demo addresses, shown with the switch on; the default is masked)](docs/images/network.png)

The Diagnosis card on a modem with a few planted faults (demo `--scenario degraded`): possible causes
in order, what to check, the evidence, the checklist for the ISP, and the part of the signal path the
open finding refers to.

![Diagnosis: findings with possible causes, what to check and an ISP checklist](docs/images/diagnosis-degraded.png)

## Home Assistant

Set `MQTT_HOST` (plus `MQTT_USERNAME` / `MQTT_PASSWORD` if your broker needs them). The exporter
publishes MQTT discovery; a device appears with the summary sensors, per-channel sensors and a
*Modem Reachable* binary sensor. Upgrading from 1.x keeps every entity and its history.
Entity list, examples and upgrade notes: [docs/home-assistant.md](docs/home-assistant.md).

**Blueprints** (notify when the Internet is down, the modem restarts, the signal turns bad, packets
are lost, lock or registration is lost, plus a daily or weekly summary). Pick your entities and the
notification of your choice in Home Assistant:

| Blueprint | Import |
|---|---|
| Internet down (and recovered) | [![Open your Home Assistant instance and show the blueprint import dialog with this blueprint.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Fmzac%2Frdkb-modem-exporter%2Fmain%2Fblueprints%2Fautomation%2Frdkb_modem_exporter%2Finternet_down.yaml) |
| Modem restarted | [![Open your Home Assistant instance and show the blueprint import dialog with this blueprint.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Fmzac%2Frdkb-modem-exporter%2Fmain%2Fblueprints%2Fautomation%2Frdkb_modem_exporter%2Fmodem_restarted.yaml) |
| Signal quality degraded or critical | [![Open your Home Assistant instance and show the blueprint import dialog with this blueprint.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Fmzac%2Frdkb-modem-exporter%2Fmain%2Fblueprints%2Fautomation%2Frdkb_modem_exporter%2Fsignal_quality.yaml) |
| Burst of uncorrectable errors | [![Open your Home Assistant instance and show the blueprint import dialog with this blueprint.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Fmzac%2Frdkb-modem-exporter%2Fmain%2Fblueprints%2Fautomation%2Frdkb_modem_exporter%2Funcorrectable_burst.yaml) |
| Lost lock or not registered | [![Open your Home Assistant instance and show the blueprint import dialog with this blueprint.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Fmzac%2Frdkb-modem-exporter%2Fmain%2Fblueprints%2Fautomation%2Frdkb_modem_exporter%2Flost_lock.yaml) |
| Daily or weekly summary | [![Open your Home Assistant instance and show the blueprint import dialog with this blueprint.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fraw.githubusercontent.com%2Fmzac%2Frdkb-modem-exporter%2Fmain%2Fblueprints%2Fautomation%2Frdkb_modem_exporter%2Fsummary.yaml) |

An example dashboard and plain automations are in [examples/home-assistant](examples/home-assistant).

## Home Assistant app

Older Home Assistant versions call apps *add-ons* (**Settings > Add-ons > Add-on store**).

[![Open your Home Assistant instance and install the RDK-B Modem Exporter app (adds the repository if needed).](https://my.home-assistant.io/badges/supervisor_app.svg)](https://my.home-assistant.io/redirect/supervisor_app/?app=3f6e2cf8_rdkb-modem-exporter&repository_url=https%3A%2F%2Fgithub.com%2Fmzac%2Fha-apps)
[![Open your Home Assistant instance and show the add app repository dialog with this repository pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fmzac%2Fha-apps)

Added the repository before 2026-12-13 as `https://github.com/mzac/ha-addons`? Keep it: GitHub redirects the old name. Do not add the new URL as well, or the app shows up twice (and a reinstall from the new one starts with empty history).

On Home Assistant OS or a Supervised install the exporter runs as an **app** from the
[`mzac/ha-apps`](https://github.com/mzac/ha-apps) repository (same image,
`ghcr.io/mzac/rdkb-modem-exporter`; amd64 and aarch64): click the badge, install *RDK-B Modem
Exporter*, set the modem password and start it. What changes compared to plain Docker:

* **Options** from the app's Configuration tab are mapped to the usual environment variables
  (an environment variable that is also set always wins). The password is never logged.
* **MQTT** needs no settings when the *Mosquitto broker* app (or any broker the Supervisor
  knows) is installed: host, port and credentials come from the Supervisor. Without a broker the
  exporter runs without Home Assistant entities and says so in the log; the options
  `mqtt_host`, `mqtt_port`, `mqtt_username`, `mqtt_password`, `mqtt_tls`, `mqtt_tls_insecure` and
  `mqtt_discovery_prefix` point it at any other broker. **EMQX does not register with the
  Supervisor**: see "Using EMQX (or another broker)" in the app's
  [DOCS.md](https://github.com/mzac/ha-apps/blob/main/rdkb-modem-exporter/DOCS.md).
* **The web UI** is in the Home Assistant sidebar (ingress): Home Assistant does the login, so the
  UI's own Basic login is not used there. The ingress port only answers the Supervisor's proxy
  (`172.30.32.2`).
* **History** lives in the app's `/data` and is part of Home Assistant backups (the app is
  stopped for a backup, so the database is consistent).
* **`/metrics`** (and `/healthz`) are on container port 8080, which Home Assistant does not
  publish by default: enable it under the app's Network tab to scrape it with Prometheus.

The image starts as root only to hand `/data` (owned by root in an app) to its service user
(uid 10001) and then drops to it; Docker and Kubernetes users should keep running it as
`10001:10001` (`--user`, `runAsUser`), as the examples do. Details: the app's
[DOCS.md](https://github.com/mzac/ha-apps/blob/main/rdkb-modem-exporter/DOCS.md).

## Quick start

### Docker

```sh
cat > modem.env <<'EOF'
MODEM_PASSWORD='your-admin-password'
EOF
chmod 600 modem.env
docker run -d --name modem --restart unless-stopped --env-file modem.env \
  -p 8080:8080 -v modem-data:/data --read-only --tmpfs /tmp --cap-drop ALL --user 10001:10001 \
  ghcr.io/mzac/rdkb-modem-exporter:2
```

Open <http://localhost:8080>; Prometheus scrapes <http://localhost:8080/metrics>. Use an env file
rather than `-e MODEM_PASSWORD=...` typed into a shared shell.

### Docker Compose

```sh
cp .env.example .env        # set MODEM_PASSWORD (single quotes if it contains $)
docker compose up -d
```

[compose.yml](compose.yml) runs the image read-only, without capabilities, with a named volume
for the history.

### Kubernetes: Helm

```sh
kubectl create namespace modem
kubectl -n modem create secret generic modem-exporter \
  --from-literal=MODEM_PASSWORD='your-admin-password'
helm install modem oci://ghcr.io/mzac/charts/rdkb-modem-exporter --version 2.2.1 \
  -n modem --set existingSecret=modem-exporter
```

The chart can also create an HTTPRoute or Ingress, a ServiceMonitor or VMServiceScrape, the alert
rules (PrometheusRule / VMRule) and a Grafana dashboard ConfigMap; see the
[chart README](charts/rdkb-modem-exporter/README.md). It never generates secrets, so it works
unchanged with Argo CD.

### Kubernetes: kustomize

```sh
kubectl create namespace modem
kubectl -n modem create secret generic rdkb-modem-exporter \
  --from-literal=MODEM_PASSWORD='your-admin-password'
kubectl -n modem apply -k deploy/kubernetes
```

`deploy/kubernetes` also holds a `prometheusrule.yaml` and a `vmrule.yaml` to add to the
kustomization if you use the Prometheus or VictoriaMetrics operator.

### Without containers

`pip install .` (Python 3.11+), then `MODEM_PASSWORD=... rdkb-modem-exporter serve`.

Subcommands: `serve` (default), `once [--pretty] [--html FILE]` (one poll, JSON to stdout; with
`--html` it parses a saved page and never contacts the modem), `capture --out FILE`,
`healthcheck`, `version`.

## Supported hardware

| Gateway | ISPs | Status |
|---|---|---|
| **XB7: Technicolor CGM4331COM**, firmware Prod_24.2_PD, bridge mode | Videotron Helix | **Tested** on a real device (fixture in `tests/fixtures/real/`) |
| XB7: CommScope TG4482A | Xfinity xFi, Rogers Ignite, Cox Panoramic, Shaw BlueCurve | Untested |
| XB6: Arris TG3482G, Technicolor CGM4140COM | Xfinity, Rogers, Cox, Shaw | Untested |
| XB8: Technicolor CGM4981COM | Xfinity, Rogers | Untested |

"Untested" means nobody has confirmed it yet: the parser is tolerant and the page layout is shared
by RDK-B firmware, so it may well work. Please [send a sanitized capture](#contributing-a-fixture).

Notes:

* The default address is `http://10.0.0.1` (the gateway's admin page).
* Some ISPs lock or hide the admin UI. If `/network_setup.jst` is not reachable, this exporter
  cannot help.
* **Bridge mode** (the tested setup) still exposes the page; router mode may differ.
* On CGM4331COM Prod_24.2_PD the error table repeats the last OFDM channel's counters in the
  **primary channel's** column, so the primary channel (16 there) has **no codeword counters**
  (`n/a`); the parser detects this and says so in its notes.
* The codeword counters are 32-bit and wrap about once a day on a busy channel; the exporter
  handles the wrap (see [docs/metrics.md](docs/metrics.md)).

## Being gentle with your modem

These gateways have small CPUs and serve their admin page slowly (4-5 s). The exporter is the
only thing that talks to the modem, and it does so conservatively:

* One poll every `POLL_INTERVAL` seconds (default 120, **minimum 60**, +/- `POLL_JITTER` %).
* One request at a time, `MODEM_REQUEST_GAP` (1 s) apart. Per poll: at most 1 login and 2 page loads.
* The admin session is **reused** (`MODEM_SESSION_MODE=reuse`): normally one login per run. A new
  login is made only when the modem dropped the session, and **never more often than
  `MODEM_LOGIN_MIN_INTERVAL`** (300 s); until then the poll reports `session_expired` and waits.
* Failed polls back off exponentially up to `MODEM_BACKOFF_MAX` (900 s); after
  `MODEM_BREAKER_THRESHOLD` (3) failures in a row it polls only at that slow rate until the modem
  answers. A rejected password backs off 5, 10, 20, 40, then 60 min: repeated bad logins can lock
  the account.
* Timeouts: 5 s to connect, 30 s to read. The session is logged out on shutdown.
* Nothing in the UI, API or `/metrics` triggers a request to the modem.

`MODEM_SESSION_MODE=per_poll` logs in and out every poll: it frees the admin page for your browser
between polls but costs a login each time.

## Configuration

All settings are environment variables. Only `MODEM_PASSWORD` (or `MODEM_PASSWORD_FILE`) is required.

| Variable | Default | Meaning |
|---|---|---|
| `MODEM_URL` | `http://10.0.0.1` | Modem address (`MODEM_HOST` is the 1.x fallback) |
| `MODEM_USERNAME` | `admin` | Lower-cased before sending |
| `MODEM_PASSWORD` / `MODEM_PASSWORD_FILE` | | The admin password (or a file holding it); never logged |
| `MODEM_TLS_VERIFY` | `false` | For `https://` modems with self-signed certificates |
| `MODEM_TIMEOUT` | `30` | Read timeout in seconds |
| `MODEM_CONNECT_TIMEOUT` | `5` | Connect timeout in seconds |
| `MODEM_REQUEST_GAP` | `1.0` | Seconds between two modem requests |
| `MODEM_SESSION_MODE` | `reuse` | `reuse` or `per_poll` |
| `MODEM_LOGIN_MIN_INTERVAL` | `300` | Minimum seconds between logins |
| `MODEM_BACKOFF_MAX` | `900` | Cap of the failure backoff |
| `MODEM_BREAKER_THRESHOLD` | `3` | Consecutive failures before polling slows to the cap |
| `POLL_INTERVAL` | `120` | Seconds between polls (minimum 60) |
| `POLL_JITTER` | `10` | Random +/- percent on each delay |
| `STALE_AFTER` | max(3 x `POLL_INTERVAL`, 600) | Seconds after which the last snapshot is no longer exported |
| `LISTEN_ADDR` | `0.0.0.0` | HTTP bind address |
| `LISTEN_PORT` | `8080` | HTTP port |
| `METRICS_ONLY` | `false` | The `LISTEN_PORT` listener answers only `/metrics`, `/healthz` and `/readyz` (no UI, no API). The Home Assistant app sets it |
| `INGRESS_PORT` | `0` (off) | A second listener for Home Assistant's ingress proxy (the app uses `8099`): no Basic login, answers only the addresses in `INGRESS_ALLOWED`, may be framed by Home Assistant. Must differ from `LISTEN_PORT` |
| `INGRESS_ALLOWED` | `172.30.32.2` | Comma list of addresses or networks allowed on the ingress port (the Supervisor's proxy). Anyone else gets 403 |
| `ADDON_MODE` | `auto` | `auto` (app mode when `SUPERVISOR_TOKEN` is set and `/data/options.json` exists), `true` or `false`. See [Home Assistant app](#home-assistant-app) |
| `EXPOSE_WAN_IP` | `true` | Show public addresses: the WAN IPv4 / IPv6, gateways, DNS, delegated prefix and link-local addresses in the API (`modem.network`), the UI, MQTT and events. `false` keeps none of them (states and lease countdowns stay). Never in metrics. The UI also masks addresses by default (see Network card) |
| `LOG_LEVEL` / `LOG_FORMAT` | `INFO` / `text` | `text` or `json` |
| `EXTENDED_STATS` | `true` | Read a few more read-only pages (connection status, hardware, LAN) from a queue: at most one extra request per poll cycle, never logs in, never fails a poll. Set `false` for the stats page only |
| `EXTENDED_INTERVAL` | `600` | Seconds between reads of the same extended page (300 to 86400) |
| `EXTENDED_PAGES` | all | Comma list limiting them to `connection_status`, `hardware`, `lan` |
| `DEBUG_SAVE_HTML` | `false` | On parse failures, save a sanitized page to the data dir |
| `DATA_DIR` | `/data` | Where `modem.db` lives |
| `HISTORY_ENABLED` | `true` | Keep history in SQLite (UI charts, 1 h / 24 h error windows) |
| `RETENTION_DAYS` | `30` | History retention |
| `DB_MAX_MB` | `256` | Size cap; oldest data is dropped first |
| `WEB_USERNAME` | unset | With `WEB_PASSWORD`: turns on HTTP Basic login for the UI and `/api/*` (see [Securing the web UI](#securing-the-web-ui)). Setting only one of the two is a start-up error |
| `WEB_PASSWORD` / `WEB_PASSWORD_FILE` | unset | The UI password (or a file holding it); never logged, shown as `***` in the config dump |
| `WEB_AUTH_METRICS` | `false` | `true` also protects `/metrics` with the same login (needs the two above). `/healthz` and `/readyz` always stay open |
| `MQTT_HOST` | unset | **MQTT is off unless this is set** |
| `MQTT_PORT` | `1883` | |
| `MQTT_USERNAME` / `MQTT_PASSWORD` | | |
| `MQTT_TLS` / `MQTT_TLS_INSECURE` | `false` | |
| `MQTT_DISCOVERY_PREFIX` | `homeassistant` | |
| `DEVICE_NAME` | `helix_modem` | Device id: only the MQTT topic prefix and unique-id stem (not a title); change it only to run a second copy next to an existing one; keep it so Home Assistant entities survive. In the app: option `device_name` |
| `MQTT_DEVICE_LABEL` | (from the modem) | Display name (cosmetic): the Home Assistant device title; app option `device_label`; default = vendor + model read from the modem, e.g. `Technicolor CGM4331COM (XB7)` |
| `MQTT_ENTITIES` | empty | extra Home Assistant entity groups, comma list of `registration`, `system`, `events` (also accepted: `lan`, `wan`, `wifi`, `moca`, `security`, `battery`; they need the extended pages and publish nothing yet). The four new default entities (Internet, Registered, Last Restart, Last Event) are always on |
| `MQTT_PER_CHANNEL` | `legacy` | `legacy` (first 4 downstream + all upstream), `all`, `none` |

## Web UI and API

| Path | What |
|---|---|
| `/` | Web UI: status pill, cards, channel tables, history charts, events, signal-level legend |
| `/metrics` | Prometheus metrics |
| `/healthz` | Liveness: the app and its poller are alive. **Never** fails because the modem is down |
| `/readyz` | Readiness |
| `/api/v1/current` | Last snapshot with bands, summary and error windows |
| `/api/v1/status` | Poller state, schedule, request timings, config (no secrets) |
| `/api/v1/history?metric=&range=` | History series (`ds_snr`, `ds_power`, `us_power`, `errors_rate`, `locked`, ...) |
| `/api/v1/diagnosis` | Findings with possible causes, what to check and an ISP checklist ([docs/diagnosis.md](docs/diagnosis.md)) |
| `/api/v1/polls`, `/api/v1/events`, `/api/v1/thresholds` | Poll log, events, the signal-level table |

The UI and API are read-only and have **no login unless you set one** (next section). Without it,
keep them on your LAN or behind your reverse proxy's authentication.

### Securing the web UI

Optional, off by default (most people run one modem on a home LAN). Set both variables and restart:

```sh
WEB_USERNAME=viewer
WEB_PASSWORD_FILE=/run/secrets/web_password     # or WEB_PASSWORD=...
```

* HTTP **Basic** auth on the UI and `/api/*`; your browser shows its own login prompt. The password
  is compared in constant time and never logged or shown (the config in `/api/v1/status` only says
  `web_auth: true`). The first 5 wrong attempts from an address are slowed down (up to 3 s each); the
  next ones get `429 Too Many Requests` with `Retry-After` at once, even with the right password,
  until 60 s after the last failure. IPv6 clients count by their /64, and at most 16 requests sleep
  at any moment, so a parallel guesser cannot tie up the server.
* `/healthz` and `/readyz` stay open so Docker and Kubernetes probes keep working.
* `/metrics` stays open by default so existing scrapers keep working. `WEB_AUTH_METRICS=true`
  protects it too; give Prometheus the same credentials:

  ```yaml
  scrape_configs:
    - job_name: modem
      basic_auth: {username: viewer, password_file: /etc/prometheus/modem-web-password}
      static_configs: [{targets: ["modem-exporter.lan:8080"]}]
  ```

  With the Prometheus or VictoriaMetrics operator use `basicAuth` on the endpoint (username and
  password are Secret references); the Helm chart wires this for you, see
  [charts/rdkb-modem-exporter](charts/rdkb-modem-exporter/README.md#securing-the-web-ui).
* **Basic auth over plain HTTP is only obfuscation**: anyone on the path can read the password.
  Put the exporter behind a reverse proxy or ingress that terminates TLS (Caddy, nginx, Traefik) for
  anything beyond a trusted LAN; the proxy can also do the login itself instead of these variables.
  Behind a proxy all clients share the proxy's address, so the failed-login lock applies to them together
  (`X-Forwarded-For` is deliberately not trusted).
* Basic auth has **no logout**: close the browser (or the tab's credentials) to sign out. The password
  travels with every request, readable on the wire without TLS. `/metrics` carries no WAN address, but
  is open unless `WEB_AUTH_METRICS=true`.

## Prometheus and Grafana

```yaml
scrape_configs:
  - job_name: modem
    scrape_interval: 60s
    static_configs:
      - targets: ["modem-exporter.lan:8080"]
```

Scraping more often than `POLL_INTERVAL` is harmless: `/metrics` never calls the modem.

* **Alert rules:** `deploy/alerts/rdkb-modem-exporter.rules.yaml` (plain Prometheus rule file:
  add it to `rule_files:`), or `deploy/kubernetes/{prometheusrule,vmrule}.yaml`, or the chart's
  `rules.*` values. Every rule works per exporter (`job`, `instance`) and with any job name.
* **Grafana dashboard:** import `deploy/grafana/rdkb-modem-exporter.json` (Dashboards > New >
  Import) or set `grafanaDashboard.enabled` in the chart for the sidecar. Pick the exporter with
  the *Exporter* variable.
* Metric reference: [docs/metrics.md](docs/metrics.md).

| Metric | Meaning |
|---|---|
| `rdkb_modem_up` | 1 if the last poll succeeded |
| `rdkb_modem_downstream_snr_db{channel}` | Downstream SNR / MER (dB) |
| `rdkb_modem_downstream_power_dbmv{channel}` | Downstream receive power (dBmV) |
| `rdkb_modem_upstream_power_dbmv{channel}` | Upstream transmit power (dBmV) |
| `rdkb_modem_downstream_codewords_total{channel,state}` | Unerrored / corrected / uncorrectable codewords |
| `rdkb_modem_downstream_channels_locked`, `rdkb_modem_upstream_channels_locked` | Locked channel counts |
| `rdkb_modem_internet_up`, `rdkb_modem_uptime_seconds` | As reported by the modem |
| `rdkb_modem_scrape_errors_total{reason}`, `rdkb_modem_logins_total{result}` | Exporter health |

## Diagnosis

The Overview has a **Diagnosis** card. When all is well it says "No problems found"; otherwise each
finding lists the *possible* causes (most likely first), what to check and the evidence numbers, and
an "If you call your ISP, tell them..." checklist with the exact numbers and a Copy button. Nineteen
rules cover power, SNR (all channels or a subset such as LTE ingress), uncorrectable errors and
bursts, lock loss with a time-of-day pattern, restarts, registration and problems on the exporter's
side; they use the same reference bands as the gauges (below). It is advice from what the modem's page
shows, never a certain verdict. API `/api/v1/diagnosis`; the rules are listed in
[docs/diagnosis.md](docs/diagnosis.md).

## Signal levels

The UI and alerts colour values with commonly cited guidance (DOCSIS 3.0 SC-QAM, DOCSIS 3.1 PHY
minimum CNR for OFDM). They are guidelines, not your ISP's provisioning limits.

| Measure | Good | Marginal | Bad |
|---|---|---|---|
| Downstream power, SC-QAM and OFDM (dBmV) | -7 to +7 | -10 to -7, +7 to +10 | below -10 or above +10 |
| Downstream SNR, SC-QAM 256-QAM (dB) | >= 33 | 30 to 33 | < 30 |
| Downstream MER, OFDM (dB) | >= 38 | 34 to 38 | < 34 |
| Upstream power, SC-QAM (dBmV) | 35 to 49 | 30 to 35, 49 to 52 | < 30 or > 52 |
| Uncorrectable codeword ratio | < 1e-6 | 1e-6 to < 1e-4 | >= 1e-4 |

## Troubleshooting

* **`login_rejected`**: wrong password, or the modem locked the account. The exporter backs off
  (up to 1 h) and will not hammer it. Fix the secret, then restart.
* **`session_expired`**: the modem ended the session (often because someone logged in to the admin
  page) less than `MODEM_LOGIN_MIN_INTERVAL` after the last login; the exporter waits, then logs in.
* **Cannot log in from your browser**: the exporter holds the admin session. Stop it for a moment,
  or set `MODEM_SESSION_MODE=per_poll`. `capture` and `once` (without `--html`) also log in: they
  open a second admin session while the service runs.
* **`unexpected_page` / `parse_error`**, or missing values after a firmware update: look at the
  *Parser notes* line in the UI, then [contribute a fixture](#contributing-a-fixture).
* **Stale data / gaps in Grafana**: per-channel series disappear `STALE_AFTER` seconds after the
  last good poll. That is intended: the gap is the outage.
* **MQTT entities `unavailable`**: the exporter or broker is down, or polls are failing; check
  `/api/v1/status`.
* **`permission denied` on `/data`**: the container runs as uid 10001. A bind-mounted directory
  must be writable by it: `sudo chown 10001:10001 ./data`. Named volumes need nothing.
* **Password with `$` in a compose `.env`**: wrap it in single quotes (`MODEM_PASSWORD='pa$$word'`),
  otherwise Compose expands it.
* **HTTPS modems**: `MODEM_URL=https://10.0.0.1`; certificates are not verified unless
  `MODEM_TLS_VERIFY=true` (gateways use self-signed certificates). Untested on real hardware.
* **The page is slow (> 20 s)**: raise `POLL_INTERVAL` and `MODEM_TIMEOUT`; check
  `rdkb_modem_request_duration_seconds`.

## Contributing a fixture

```sh
docker run --rm -it --env-file modem.env -v "$PWD:/out" ghcr.io/mzac/rdkb-modem-exporter:2 \
  capture --out /out/page.html
```

`capture` logs in once and saves the stats page after removing everything that is not on an
allow-list: every form value whose label is not a known-safe field, input and textarea values,
scripts, comments, MACs, public IPv4/IPv6 addresses. It aborts if your password is still in the
output. **Read the file before sharing it**, then open a *New modem* issue with it and your model,
firmware and ISP. Details: [docs/fixtures.md](docs/fixtures.md) and [CONTRIBUTING.md](CONTRIBUTING.md).

## Security

* The UI, API and `/metrics` are read-only and unauthenticated unless you set `WEB_USERNAME` +
  `WEB_PASSWORD` (see Securing the web UI); nothing in them can reach the modem.
* Traffic to the modem is plain HTTP by default because that is what the gateway serves on the LAN.
* The admin password is read from the environment or a file and never logged, stored, or exposed.
* Never stored or exported: serial numbers, MAC addresses, Wi-Fi names or keys. The WAN IP is in the
  API, MQTT and events only while `EXPOSE_WAN_IP=true` (and never a metric); the web UI also masks
  them until you click one.
* The container runs as a non-root user with a read-only root filesystem. Images and charts carry
  build provenance attestations: `gh attestation verify oci://ghcr.io/mzac/rdkb-modem-exporter:2.2.1 --owner mzac`.

Report vulnerabilities privately: [SECURITY.md](SECURITY.md).

**Publishing note (maintainers):** both GHCR packages, `rdkb-modem-exporter` and
`charts/rdkb-modem-exporter`, must be made public after the first release, or pulls need
credentials. See [RELEASING.md](RELEASING.md).

## Development

```sh
python -m venv .venv && . .venv/bin/activate
pip install --require-hashes -r requirements-dev.txt
pip install --no-deps -e . && ruff check . && ruff format --check . && pytest -q
rdkb-modem-exporter once --pretty --html tests/fixtures/real/prod_24.2_PD.html   # no modem needed
scripts/check-sync.sh   # versions and the copied dashboards/rules agree
```

More in [CONTRIBUTING.md](CONTRIBUTING.md); releases: [RELEASING.md](RELEASING.md).

License: MIT, see [LICENSE](LICENSE). Bundled: uPlot (MIT) and the path data of a few Material Design
Icons by Pictogrammers (Apache 2.0); see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
Changes: [CHANGELOG.md](CHANGELOG.md).
