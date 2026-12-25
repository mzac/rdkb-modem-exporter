# Contributing

Thanks for helping. The most useful contribution is a **sanitized capture of your modem's
page** so the parser can be tested against more hardware.

## Never post secrets

Issues are public. Do not paste your admin password, a raw (`--raw`) capture, serial numbers, MAC
addresses, Wi-Fi names or keys. Use `capture` without `--raw` and read the file first.

## Development setup

Python 3.11+ (CI uses 3.15, like the image).

```sh
python -m venv .venv && . .venv/bin/activate
pip install --require-hashes -r requirements-dev.txt
pip install --no-deps -e .
ruff check . && ruff format --check . && pytest -q
scripts/check-sync.sh
```

No modem is needed: the tests use fixtures and a fake modem served on 127.0.0.1, and they fail if
anything tries to reach another host. `rdkb-modem-exporter once --pretty --html FILE` parses a
saved page offline.

## Demo mode and screenshots

`rdkb-modem-exporter demo` serves the real UI, API and `/metrics` on **synthetic** data: 10 days of
seeded history (16 SC-QAM + 2 OFDM downstream, 4 upstream channels, a gentle daily drift, a few
correctable-error bursts, one uncorrectable spike, one failed poll and one outage with a modem
reboot) written through the real storage code, then a new reading every `--interval` seconds. No
modem is contacted and the data is generic (CGM4331COM, `Prod_24.2_PD`, WAN `203.0.113.42`).
Options: `--port`, `--addr` (default 127.0.0.1), `--days`, `--interval`, `--data-dir`, `--seed`;
`WEB_USERNAME`/`WEB_PASSWORD` work too, to try the login. The generator is `src/rdkb_modem_exporter/demo.py`.

```sh
pip install playwright pillow && playwright install chromium    # once; not part of the dev deps
python scripts/screenshots.py          # rewrites docs/images/*.png from the demo data
python scripts/ui_check.py             # layout + console-error check of the UI (demo or any URL)
```

Never put a screenshot of a real modem into the repository: it shows your WAN IP and signal data.

Dependencies are pinned with hashes. To change one, edit `requirements.in` or
`requirements-dev.in` and recompile both files:

```sh
pip install pip-tools==7.7.0
pip-compile --generate-hashes --strip-extras -o requirements.txt requirements.in
pip-compile --generate-hashes --strip-extras -o requirements-dev.txt requirements-dev.in
```

## Adding a modem (fixture + parser alias)

1. `rdkb-modem-exporter capture --out page.html` (see [docs/fixtures.md](docs/fixtures.md)).
2. Copy it to `tests/fixtures/real/<firmware>.html`. `test_real_pages_invariants` parses every
   file there; add a test in `tests/test_parser.py` that pins channel counts and a few values.
3. If a row label is spelled differently, add one line to `ROW_ALIASES` in `parser.py` (form
   labels: `_INFO_ALIASES`). Do not loosen the sanitizer's `SAFE_LABELS` unless the field can never
   hold personal data.
4. Run the suite and open a pull request with the model, firmware and ISP.

## Rules, dashboard and versions

The chart files are the source: `charts/rdkb-modem-exporter/files/alerts.yaml` and
`charts/rdkb-modem-exporter/dashboards/rdkb-modem-exporter.json`. After editing them run
`scripts/check-sync.sh --fix` to refresh the copies in `deploy/`. Alert rules have promtool unit
tests in `tests/rules/alerts_test.yaml` (`promtool test rules tests/rules/alerts_test.yaml`).
The version lives in `src/rdkb_modem_exporter/__init__.py`, `Chart.yaml` (version + appVersion),
`deploy/kubernetes/kustomization.yaml` and the top `CHANGELOG.md` heading; `check-sync.sh` checks
they agree.

## Style

`ruff` (lint + format, line length 100). Modem-derived text reaches the UI through `textContent`
only (no `innerHTML`); the page must work under the strict CSP (`default-src 'self'`).
