# Metrics and measured modem behaviour

All metrics are prefixed `rdkb_modem_`. `/metrics` reads the exporter's memory only: scraping it
never contacts the modem.

## Staleness

Per-modem families (everything under *Modem* and *Channels* below) are exported only while the
last good snapshot is younger than `STALE_AFTER` (default max(3 x `POLL_INTERVAL`, 600 s), i.e.
10 minutes at the default 120 s poll). After that they disappear, so an outage shows as a gap in
Grafana rather than flat "all good" lines, and `RdkbModemUnreachable` / `RdkbModemNoData` speak.
*Exporter health* metrics are always present.

## Exporter health

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `rdkb_modem_exporter_build_info` | gauge | `version` | Always 1 |
| `rdkb_modem_up` | gauge | | 1 if the last poll succeeded, 0 if it failed or none finished yet |
| `rdkb_modem_last_scrape_timestamp_seconds` | gauge | | Unix time of the last poll attempt |
| `rdkb_modem_last_scrape_success_timestamp_seconds` | gauge | | Unix time of the last successful poll |
| `rdkb_modem_scrape_duration_seconds` | gauge | | Duration of the last poll (login, fetch, parse) |
| `rdkb_modem_scrapes_total` | counter | `result` | Polls since start (`success`, `error`) |
| `rdkb_modem_scrape_errors_total` | counter | `reason` | Failed polls by reason (below) |
| `rdkb_modem_logins_total` | counter | `result` | Login attempts (`success`, `rejected`, `error`) |
| `rdkb_modem_consecutive_failures` | gauge | | Failed polls in a row |
| `rdkb_modem_backoff_seconds` | gauge | | Current delay while backing off (0 = normal) |
| `rdkb_modem_circuit_open` | gauge | | 1 while polling is slowed to `MODEM_BACKOFF_MAX` |
| `rdkb_modem_request_duration_seconds` | histogram | `page` | HTTP requests to the modem (`login`, `stats`, `logout`) |
| `rdkb_modem_request_timeouts_total` | counter | `page` | Requests that timed out |
| `rdkb_modem_parse_warnings` | gauge | | Parser notes in the last good poll (shown in the UI) |
| `rdkb_modem_poll_interval_seconds` | gauge | | Configured poll interval |
| `rdkb_modem_db_size_bytes` | gauge | | History database size (history on) |
| `rdkb_modem_db_write_errors_total` | counter | | Failed history writes |
| `rdkb_modem_mqtt_enabled` | gauge | | 1 if MQTT is configured |
| `rdkb_modem_mqtt_connected` | gauge | | 1 if connected to the broker (MQTT on) |
| `rdkb_modem_mqtt_publish_errors_total` | counter | | Failed publishes (MQTT on) |

Poll failure reasons: `unreachable`, `timeout`, `http_error`, `login_rejected`,
`session_expired` (the modem ended the session inside `MODEM_LOGIN_MIN_INTERVAL`: the exporter
waits before logging in again), `unexpected_page` (no channel tables: not the stats page),
`parse_error`, `internal`.

## Modem

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `rdkb_modem_info` | gauge | `vendor`, `model`, `product_type`, `firmware`, `hardware_version` | Always 1; identification from the page |
| `rdkb_modem_internet_up` | gauge | | 1 if the modem reports Internet active |
| `rdkb_modem_uptime_seconds` | gauge | | Modem uptime |
| `rdkb_modem_downstream_channels` / `_locked` | gauge | | Downstream channels listed / locked |
| `rdkb_modem_upstream_channels` / `_locked` | gauge | | Upstream channels listed / locked |
| `rdkb_modem_boot_timestamp_seconds` | gauge | | Unix time the modem booted: poll time minus uptime, held steady (moves only when it differs by more than 120 s) |
| `rdkb_modem_reboots_total` | counter | | Uptime resets seen by this process since it started (not persisted: a counter may reset) |
| `rdkb_modem_cm_registered` | gauge | | 1 when all seven registration steps are Complete; absent when the firmware does not show them |
| `rdkb_modem_cm_init_step_complete` | gauge | `step` | 1 per Complete step: `hardware`, `downstream`, `ranging`, `dhcp`, `tod`, `config`, `registration` |
| `rdkb_modem_primary_downstream_channel` | gauge | | Channel ID of the primary downstream channel |
| `rdkb_modem_dhcp_lease_remaining_seconds` | gauge | `family` (`4`) | Time left on the WAN DHCP lease (absent when blank, e.g. bridge mode IPv6) |
| `rdkb_modem_bridge_mode` | gauge | | 1 in bridge mode |
| `rdkb_modem_memory_bytes` | gauge | `kind` | Modem DRAM / flash (`dram_total`, `dram_used`, `dram_available`, `flash_*`), from the hardware page (extended pages) |
| `rdkb_modem_lan_port_up` / `rdkb_modem_lan_port_speed_bits_per_second` | gauge | `port` | Ethernet ports, from the LAN page |
| `rdkb_modem_lan_clients` | gauge | | Clients the modem lists, from the connection status page |
| `rdkb_modem_page_up` / `rdkb_modem_page_last_success_timestamp_seconds` | gauge | `page` | Health of each extended page read |
| `rdkb_modem_events_total` | counter | `kind`, `severity` | Derived events since this process started |

The WAN IP is never a metric.

## Channels

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `rdkb_modem_downstream_channel_info` | gauge | `channel`, `modulation`, `type` | Always 1; `type` = `sc-qam`, `ofdm`, `unknown` |
| `rdkb_modem_downstream_locked` | gauge | `channel` | 1 if locked |
| `rdkb_modem_downstream_frequency_hertz` | gauge | `channel` | Centre frequency |
| `rdkb_modem_downstream_snr_db` | gauge | `channel` | SNR (SC-QAM) or MER (OFDM), dB |
| `rdkb_modem_downstream_power_dbmv` | gauge | `channel` | Receive power, dBmV |
| `rdkb_modem_downstream_codewords_total` | counter | `channel`, `state` | `unerrored`, `corrected`, `uncorrectable` codewords as counted by the modem |
| `rdkb_modem_upstream_channel_info` | gauge | `channel`, `channel_type`, `modulation`, `type` | Always 1; `type` = `sc-qam`, `ofdma`, `unknown` |
| `rdkb_modem_upstream_locked` | gauge | `channel` | 1 if locked |
| `rdkb_modem_upstream_frequency_hertz` | gauge | `channel` | Centre frequency |
| `rdkb_modem_upstream_power_dbmv` | gauge | `channel` | Transmit power, dBmV |
| `rdkb_modem_upstream_symbol_rate` | gauge | `channel` | Symbol rate as printed by the modem (ksym/s) |

### Codeword counters

* They are **32-bit and wrap at 2^32**. A 256-QAM channel carries about 45 000 codewords/s, so
  `unerrored` wraps about every 26 hours (the OFDM counters too). Prometheus `rate()` /
  `increase()` treat a wrap as a counter reset (a small undercount for that interval). The
  exporter's own history, UI error windows and events detect a wrap within the same modem boot and
  count it correctly; only a real reset (modem reboot) produces a `counters_reset` event.
* On CGM4331COM Prod_24.2_PD the error table repeats the last OFDM channel's counters in the
  primary channel's column. Two channels cannot report three identical large counters, so the
  parser keeps them only for the OFDM channel: the **primary channel has no codeword counters**
  (no series, `n/a` in the UI) and a parser note says so.
* Deltas across an outage are kept as long as the modem did not reboot (gap up to 2 h), so the
  errors of the incident are not lost.

## Measured on a Videotron CGM4331COM (Prod_24.2_PD)

Login about 1.3 s, status page about 4.6 s (4.4-5.4 s), first poll about 7 s. A session stayed
valid after 605 s idle (no expiry seen up to that point), so the default 120 s poll keeps one
session for days: in 8 polls at 60 s, one login in total.
