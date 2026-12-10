# Implementation notes (delete before release)

Deviations from /root/research/helix-review.md:
* Branch `modernize` (task), not `rewrite-2.0`. Renamed to rdkb-modem-exporter; metric prefix `rdkb_modem_`; DB file `modem.db`; HA topics/unique_ids/DEVICE_NAME unchanged.
* STALE_AFTER default 1800 (max(3*poll, 2*backoff_max)) so /metrics keeps values during backoff.
* POLL_INTERVAL < 60 is clamped with a warning, not an error.
* Session is kept on timeout/5xx and dropped only on unreachable.
* Sanitizer is allowlist-based (SAFE_LABELS); a blocklist missed "WPS PIN" on the real page.
* Additions: login rate limit, circuit breaker, request-duration histogram, MODEM_KEEPALIVE.
* IPv6 detection via ipaddress validation. requires-python >=3.11 (image is 3.13).

Unverified against the real modem / environment:
* CSP vs uPlot in a real browser (no browser on tj); app.js passes `node --check` only.
* Docker image never built (no docker on tj); Dockerfile mirrors the venv install that was tested in a clean venv.
* Real error table: channel 16 counters equal channel 255's; the join by channel id is ambiguous there.
* Whether a held admin session blocks browser logins on this firmware (untestable here).
* Failure modes (rejected login) were tested with the fake modem only, to protect the real account.
* Other models/firmware: only Prod_24.2_PD seen.
