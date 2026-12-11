# Releasing

Releases are cut from `main` by pushing a tag `vX.Y.Z`. The `release` workflow first runs the
full CI (`ci.yml`) on the tagged commit; only if it passes does it publish:

* image `ghcr.io/mzac/rdkb-modem-exporter:X.Y.Z`, `:X.Y` and `:X` (amd64 + arm64; no `latest`),
  with SBOM, max-mode provenance and a GitHub build provenance attestation;
* chart `oci://ghcr.io/mzac/charts/rdkb-modem-exporter` version `X.Y.Z`, attested both as the OCI
  artifact and as the `.tgz`;
* a GitHub Release `vX.Y.Z` with the CHANGELOG section and the chart `.tgz` attached.

## Checklist

1. Version `X.Y.Z` in all five places, then `scripts/check-sync.sh`:
   * `src/rdkb_modem_exporter/__init__.py` (`__version__`)
   * `Dockerfile` (`io.hass.version` label)
   * `charts/rdkb-modem-exporter/Chart.yaml` (`version` and `appVersion`; bump the chart `version`
     on chart-only changes too)
   * `deploy/kubernetes/kustomization.yaml` (`newTag`)
   * `CHANGELOG.md`: top heading `## [X.Y.Z] - YYYY-MM-DD` (replace `unreleased` with the date)
2. Alerts or dashboard changed? `scripts/check-sync.sh --fix`, commit the copies.
3. Dependencies changed? Recompile both requirements files with hashes (CONTRIBUTING.md).
4. CI green on `main`, including the image build and its smoke test.
5. Before the first release of a new major/minor: open the UI of the CI-built image in a real
   browser (no CSP errors in the console, charts draw, light/dark, phone width), and run it
   against a real modem for 24 h (one login in total, no false `counters_reset` at the daily
   counter wrap, HA entities keep their ids and history).
6. The repository must already be named `rdkb-modem-exporter` (image source label, chart
   `sources`, README links).
7. Tag and push:
   ```sh
   git tag -a vX.Y.Z -m "vX.Y.Z" && git push origin vX.Y.Z
   ```
   Tags must be `v` + exactly the version in the files; the workflow refuses a mismatch.
   Never move or re-use a published tag: release `X.Y.Z+1` instead.
8. After the first release only: make both GHCR packages **public** (GitHub > Packages >
   `rdkb-modem-exporter` and `charts/rdkb-modem-exporter` > Package settings > Change visibility),
   and link them to this repository if GitHub did not.
9. Check the release:
   ```sh
   gh attestation verify oci://ghcr.io/mzac/rdkb-modem-exporter:X.Y.Z --owner mzac
   gh attestation verify oci://ghcr.io/mzac/charts/rdkb-modem-exporter:X.Y.Z --owner mzac
   gh release download vX.Y.Z -p '*.tgz' && gh attestation verify rdkb-modem-exporter-X.Y.Z.tgz --owner mzac
   docker run --rm ghcr.io/mzac/rdkb-modem-exporter:X.Y.Z version
   ```

## Repository settings (once)

Description:

> Prometheus exporter, web UI and Home Assistant (MQTT) bridge for RDK-B cable gateways (Xfinity, Rogers, Cox, Shaw, Videotron XB6/XB7/XB8): DOCSIS signal levels and errors

Topics (GitHub allows 20; `homelab` is the first to add if one is ever dropped):

`docsis` `cable-modem` `prometheus-exporter` `prometheus` `home-assistant` `mqtt` `grafana`
`helm-chart` `kubernetes` `docker` `rdk-b` `xfinity` `comcast` `xb6` `xb7` `xb8`
`rogers` `cox` `videotron` `technicolor`

```sh
gh repo edit mzac/rdkb-modem-exporter \
  --description "Prometheus exporter, web UI and Home Assistant (MQTT) bridge for RDK-B cable gateways (Xfinity, Rogers, Cox, Shaw, Videotron XB6/XB7/XB8): DOCSIS signal levels and errors" \
  --add-topic docsis,cable-modem,prometheus-exporter,prometheus,home-assistant,mqtt,grafana,helm-chart,kubernetes,docker,rdk-b,xfinity,comcast,xb6,xb7,xb8,rogers,cox,videotron,technicolor
```

Also: enable *Private vulnerability reporting* (Settings > Security), Dependabot alerts, and a
branch protection rule on `main` requiring the CI checks.
