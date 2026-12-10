# rdkb-modem-exporter

Prometheus exporter, live web UI and Home Assistant MQTT bridge for **RDK-B cable gateways**
(Technicolor / Compal XB-series modems running the RDK-B "admin" web UI). It logs in to the
modem's local admin page, reads the DOCSIS channel tables (power, SNR/MER, lock, codeword
errors), and serves them as metrics, JSON, a small history UI and MQTT discovery topics.

Formerly `helix_modem_stats` (1.x). Metrics are now prefixed `rdkb_modem_`; Home Assistant
entities keep their old unique ids. See [CHANGELOG.md](CHANGELOG.md) for the breaking changes.

## Supported hardware

| Gateway | Firmware | Status |
|---|---|---|
| Videotron Helix / Technicolor CGM4331COM (XB7), bridge mode | Prod_24.2_PD | **Tested** against a real device (fixture in `tests/fixtures/real/`) |
| Other XB6 / XB7 / XB8 (Xfinity, Rogers, Cox, Shaw) | various | Untested. The parser is tolerant, but nobody has confirmed it. Send a fixture (below) |

Caveats:

* Xfinity and some other ISPs lock or hide the admin UI, or serve different pages. If
  `/network_setup.jst` is not reachable, this exporter cannot help.
* **Bridge mode** (the tested setup) still exposes the page. In router mode the layout may differ.
* The admin login is a web form. The exporter holds an admin session while it runs, which can
  block you from logging in with a browser (see Troubleshooting).

## Quick start

```sh
cp .env.example .env        # set MODEM_PASSWORD
docker compose up -d
open http://localhost:8080  # UI; /metrics for Prometheus
```

Without Docker: `pip install .` then `MODEM_PASSWORD=... rdkb-modem-exporter serve`.
Kubernetes: the Helm chart in `charts/rdkb-modem-exporter` or the manifests in `deploy/kubernetes`.
Both refuse to start without a password source; use `kubectl create secret generic`, never a
filled-in manifest.

Subcommands: `serve`, `once [--pretty] [--html FILE]`, `capture --out FILE`, `healthcheck`, `version`.

## Being gentle with your modem

These gateways have small CPUs and few admin sessions. The exporter is the only thing that talks
to the modem and does so conservatively:

* One poll every `POLL_INTERVAL` seconds (default 120, **minimum 60**, +/- `POLL_JITTER` %).
* One request at a time, `MODEM_REQUEST_GAP` (1 s) apart. Per poll: at most 1 login and 2 page loads.
* The login session is **reused** between polls (`MODEM_SESSION_MODE=reuse`), so normally there is
  one login per run, not one per poll. A new login is only made if the modem dropped the session,
  and never more often than `MODEM_LOGIN_MIN_INTERVAL` (300 s).
* Failures back off exponentially up to `MODEM_BACKOFF_MAX` (900 s). After
  `MODEM_BREAKER_THRESHOLD` (3) consecutive failures polling is paused at that slow rate until the
  modem answers. A rejected password backs off 5 min, 10 min, ... up to 1 h and is never retried
  quickly: repeated bad logins can lock the account.
* Timeouts: 5 s to connect, 30 s to read (the page takes about 4.5 s on the tested gateway).
* On shutdown the session is logged out.
* `MODEM_KEEPALIVE=true` sends one light request between polls so the session never idles out
  (see the measured values in `docs/metrics.md`; off by default).

`per_poll` mode logs in and out every poll. It frees the modem for your browser between polls but
costs a login each time; use it only if you need to open the admin UI yourself.

## Configuration

All settings are environment variables. Only `MODEM_PASSWORD` (or `MODEM_PASSWORD_FILE`) is required.

| Variable | Default | Meaning |
|---|---|---|
| `MODEM_URL` | `http://10.0.0.1` | Modem address (`MODEM_HOST` is the 1.x fallback) |
| `MODEM_USERNAME` | `admin` | Lower-cased before sending |
| `MODEM_PASSWORD` / `MODEM_PASSWORD_FILE` | | The admin password; never logged |
| `MODEM_TLS_VERIFY` | `false` | For `https://` modems with self-signed certificates |
| `MODEM_TIMEOUT` | `30` | Read timeout in seconds |
| `MODEM_CONNECT_TIMEOUT` | `5` | Connect timeout in seconds |
| `MODEM_REQUEST_GAP` | `1.0` | Seconds between two modem requests |
| `MODEM_SESSION_MODE` | `reuse` | `reuse` or `per_poll` |
| `MODEM_LOGIN_MIN_INTERVAL` | `300` | Minimum seconds between logins |
| `MODEM_BACKOFF_MAX` | `900` | Cap of the failure backoff |
| `MODEM_BREAKER_THRESHOLD` | `3` | Consecutive failures before polling slows to the cap |
| `MODEM_KEEPALIVE` | `false` | Keep the session alive between polls |
| `MODEM_KEEPALIVE_INTERVAL` | `300` | Idle seconds before a keep-alive request |
| `POLL_INTERVAL` | `120` | Seconds between polls (minimum 60) |
| `POLL_JITTER` | `10` | Random +/- percent on each delay |
| `STALE_AFTER` | `1800` | Seconds before the last snapshot stops being exported |
| `LISTEN_ADDR` | `0.0.0.0` | HTTP bind address |
| `LISTEN_PORT` | `8080` | HTTP port |
| `EXPOSE_WAN_IP` | `true` | Include the WAN IP in the API and MQTT (never in metrics) |
| `LOG_LEVEL` / `LOG_FORMAT` | `INFO` / `text` | `text` or `json` |
| `DEBUG_SAVE_HTML` | `false` | On parse failures, save a sanitized page to the data dir |
| `DATA_DIR` | `/data` | Where `modem.db` lives |
| `HISTORY_ENABLED` | `true` | Keep history in SQLite (UI, error windows) |
| `RETENTION_DAYS` | `30` | History retention |
| `DB_MAX_MB` | `256` | Size cap; oldest data is dropped first |
| `MQTT_HOST` | unset | **MQTT is off unless this is set** |
| `MQTT_PORT` | `1883` | |
| `MQTT_USERNAME` / `MQTT_PASSWORD` | | |
| `MQTT_TLS` / `MQTT_TLS_INSECURE` | `false` | |
| `MQTT_DISCOVERY_PREFIX` | `homeassistant` | |
| `DEVICE_NAME` | `helix_modem` | Topic prefix and unique-id stem; keep it so Home Assistant entities survive |
| `MQTT_PER_CHANNEL` | `legacy` | `legacy` (first 4 downstream + all upstream), `all`, `none` |

## Endpoints

`/` UI, `/metrics`, `/healthz` (the app is alive; **never** fails because the modem is down),
`/readyz`, `/api/v1/{status,current,history,polls,events,thresholds}`. There is no login: put it
behind your reverse proxy's authentication if it is reachable from outside. See `docs/metrics.md`.

## Home Assistant

See `docs/home-assistant.md`. Upgrading from 1.x keeps all entities.

## Troubleshooting

* `login_rejected`: wrong password, or the modem locked the account. Wait, then fix the secret.
  The exporter backs off and will not hammer it.
* Cannot log in from your browser: the exporter holds the admin session. Stop it, or set
  `MODEM_SESSION_MODE=per_poll`.
* `unexpected_page`: the modem returned a page without channel tables. Capture it (below).
* `parse_error` / values missing: see Contributing a fixture.
* The page is slow (>20 s): raise `POLL_INTERVAL` and `MODEM_TIMEOUT`; check `rdkb_modem_request_duration_seconds`.

## Contributing a fixture

Run `rdkb-modem-exporter capture --out page.html` against your modem. It logs in once and saves
the page after removing passwords, keys, SSIDs, MACs, public IPs and every free-text field not on
an allow-list; it aborts if your password is still in the output. Check the file, then open an
issue with it and your model and firmware. Details: `docs/fixtures.md`.

## Development

```sh
pip install --require-hashes -r requirements.txt && pip install pytest pytest-cov ruff
pip install --no-deps -e . && ruff check . && ruff format --check . && pytest -q
scripts/check-sync.sh   # versions and the copied dashboards/rules agree
```

License: MIT, see [LICENSE](LICENSE). Bundled uPlot is MIT (`static/vendor/LICENSE.uPlot`).
