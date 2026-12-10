# Security policy

## Reporting a vulnerability

Please report security problems **privately** through GitHub:
*Security* tab > *Report a vulnerability* (private vulnerability reporting). Do not open a public
issue, and never post your modem password, a raw page capture, serial numbers or MAC addresses.
You should get an answer within a week.

## Supported versions

| Version | Supported |
|---|---|
| 2.x | yes (latest minor) |
| 1.x (`helix_modem_stats`) | no |

## Threat model in short

* The web UI, JSON API and `/metrics` are **unauthenticated by design** and read-only. Nothing in
  them can make the exporter contact the modem. Expose them only on a trusted network or behind
  your reverse proxy's authentication.
* The connection to the modem is **plain HTTP** by default, because that is what the gateway
  serves on the LAN. `https://` works if your gateway offers it (certificate checks are off unless
  `MODEM_TLS_VERIFY=true`).
* The modem password comes from the environment or a file; it is never logged, stored, put in
  metrics, the API, MQTT or the UI. A `MODEM_URL` with credentials in it is refused without being
  echoed.
* Never stored or exported: serial numbers, MAC addresses, Wi-Fi names, keys or PINs. The WAN IP
  appears in the API, MQTT and events only while `EXPOSE_WAN_IP=true`, never in metrics.
* `capture` sanitizes with an allow-list and aborts if the password survives; `--raw` files are
  written owner-only (0600).

## Supply chain

Release images and charts are built by GitHub Actions from a tagged commit after the full test
suite passed, with dependency hashes pinned, actions pinned to commit SHAs and a pinned base image
digest. Each carries a build provenance attestation:

```sh
gh attestation verify oci://ghcr.io/mzac/rdkb-modem-exporter:2.0.0 --owner mzac
gh attestation verify oci://ghcr.io/mzac/charts/rdkb-modem-exporter:2.0.0 --owner mzac
gh attestation verify rdkb-modem-exporter-2.0.0.tgz --owner mzac   # chart from the GitHub Release
```
