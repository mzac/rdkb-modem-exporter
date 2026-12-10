# Metrics and measured modem behaviour

All metrics are prefixed `rdkb_modem_`. Channel families (`downstream_*`, `upstream_*`, `info`,
`uptime_seconds`, ...) disappear when the last snapshot is older than `STALE_AFTER`; health
metrics always stay.

Health: `up`, `last_scrape_timestamp_seconds`, `last_scrape_success_timestamp_seconds`,
`scrape_duration_seconds`, `scrapes_total{result}`, `scrape_errors_total{reason}`,
`logins_total{result}`, `consecutive_failures`, `backoff_seconds`, `circuit_open`,
`request_duration_seconds{page}` (histogram), `request_timeouts_total{page}`, `parse_warnings`,
`poll_interval_seconds`, `exporter_build_info`, `db_*`, `mqtt_*`.

Channels: `downstream_{snr_db,power_dbmv,frequency_hertz,locked,channel_info}`,
`downstream_codewords_total{channel,state}`, `upstream_{power_dbmv,frequency_hertz,symbol_rate,locked,channel_info}`,
`downstream_channels(_locked)`, `upstream_channels(_locked)`, `internet_up`, `info{model,firmware,hardware_version}`.
The WAN IP is never a metric.

Reasons for failed polls: unreachable, timeout, http_error, login_rejected, unexpected_page, parse_error, internal.

## Measured on a Videotron CGM4331COM (Prod_24.2_PD)

See `IMPLEMENTATION_NOTES.md`/CHANGELOG for the figures taken during development: login about
1.3 s, status page about 4.6 s, first poll about 7 s, reused-session polls 4.4-5.4 s.
