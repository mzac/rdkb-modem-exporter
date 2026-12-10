# rdkb-modem-exporter Helm chart

Prometheus exporter, web UI and Home Assistant (MQTT) bridge for RDK-B cable gateways
(Xfinity, Rogers, Cox, Shaw, Videotron XB6/XB7/XB8). One pod polls the gateway's admin page
(gently: one request at a time, every 120 s by default) and serves the UI, a JSON API and
`/metrics`. Project page: <https://github.com/mzac/rdkb-modem-exporter>.

## Install

The chart is published as an OCI artifact on GHCR.

```sh
kubectl create namespace modem
# the modem's admin password: create the Secret yourself (never `kubectl apply` a typed Secret)
kubectl -n modem create secret generic modem-exporter \
  --from-literal=MODEM_PASSWORD='your-admin-password'

helm install modem oci://ghcr.io/mzac/charts/rdkb-modem-exporter --version 2.0.0 \
  -n modem --set existingSecret=modem-exporter
```

Then open the UI with `kubectl -n modem port-forward svc/modem-rdkb-modem-exporter 8080:8080`
and <http://127.0.0.1:8080>, or enable `httpRoute` / `ingress`. The UI has **no login**: put it
behind your proxy's authentication or keep it internal.

Rendering without `existingSecret` or `modem.password` fails on purpose.

### Secrets

| Key in the Secret | Used for | Required |
|---|---|---|
| `MODEM_PASSWORD` | the gateway's admin password | yes |
| `MQTT_USERNAME` | MQTT user (or set `mqtt.username` as a plain value) | no |
| `MQTT_PASSWORD` | MQTT password | no |
| `WEB_PASSWORD` | web UI password, when `web.auth.enabled` | with `web.auth` |
| `WEB_USERNAME` | same user name again: read ONLY by the scrape `basicAuth` (the pod gets it as a plain value) | with `web.auth.metrics` and your own Secret |

Key names can be changed with `secretKeys.*`. `modem.password` / `mqtt.password` make the chart
render its own Secret: convenient for a quick test, but the password then lives in your values
file and in the Helm release. Prefer `existingSecret`.

### Securing the web UI

```sh
kubectl -n modem create secret generic modem-exporter \
  --from-literal=MODEM_PASSWORD='the-modem-admin-password' \
  --from-literal=WEB_USERNAME=viewer --from-literal=WEB_PASSWORD='a-long-password'
helm upgrade --install modem oci://ghcr.io/mzac/charts/rdkb-modem-exporter -n modem \
  --set existingSecret=modem-exporter --set web.auth.enabled=true --set web.auth.username=viewer
```

HTTP Basic auth on the UI and `/api/*`; `/healthz` and `/readyz` (the probes) stay open. `/metrics`
stays open unless `web.auth.metrics=true`; then the ServiceMonitor / VMServiceScrape the chart
renders get `basicAuth` pointing at keys `WEB_USERNAME` and `WEB_PASSWORD` of the same Secret (the
chart-made Secret has both; with your own Secret add the `WEB_USERNAME` key). Basic auth over plain
HTTP is only obfuscation: terminate TLS at your ingress / HTTPRoute.

### Argo CD / GitOps

Use `existingSecret` (create the Secret out of band, or with Sealed Secrets / External
Secrets). The chart never uses Helm `lookup`, so Argo CD renders it the same way every time.
`replicas` is fixed at 1 and the strategy is `Recreate`: two pollers would double the load on
the modem and fight over its single admin session.

## Values

| Value | Default | Meaning |
|---|---|---|
| `modem.url` | `http://10.0.0.1` | Gateway admin URL (`http://host` or `https://host[:port]`, no path) |
| `modem.username` | `admin` | Admin user |
| `modem.tlsVerify` | `false` | Verify the certificate (https only; gateways use self-signed ones) |
| `modem.timeout` / `modem.connectTimeout` | `30` / `5` | Read / connect timeout, seconds |
| `modem.requestGap` | `1.0` | Pause between two requests to the modem, seconds |
| `modem.sessionMode` | `reuse` | `reuse` keeps one admin session; `per_poll` logs in and out every poll |
| `modem.loginMinInterval` | `300` | At most one login per this many seconds |
| `modem.backoffMax` | `900` | Cap of the exponential backoff after failed polls, seconds |
| `modem.breakerThreshold` | `3` | Failed polls in a row before polling slows to `backoffMax` |
| `web.auth.enabled` | `false` | HTTP Basic login for the UI and API (see above) |
| `web.auth.username` | `""` | Login name (plain value, required when enabled) |
| `web.auth.password` | `""` | Chart-made Secret only; prefer `existingSecret` key `WEB_PASSWORD` |
| `web.auth.metrics` | `false` | Also protect `/metrics`; wires `basicAuth` into the ServiceMonitor / VMServiceScrape |
| `pollInterval` | `120` | Seconds between polls (minimum 60) |
| `pollJitter` | `10` | +/- percent random jitter on every delay |
| `staleAfter` | `""` | Seconds after which the last snapshot is no longer exported; empty = max(3 x pollInterval, 600) |
| `exposeWanIp` | `true` | Publish the WAN IPv4 in the API, MQTT and events |
| `logLevel` / `logFormat` | `INFO` / `text` | `DEBUG`..`ERROR`; `text` or `json` |
| `history.enabled` | `true` | SQLite history for the UI charts and the 1 h / 24 h error windows |
| `history.retentionDays` / `history.maxSizeMb` | `30` / `256` | Kept days / size cap of the database |
| `persistence.enabled` | `true` | PVC for the history (`false` = emptyDir) |
| `persistence.size` / `storageClass` / `existingClaim` | `1Gi` / `""` / `""` | PVC settings (`storageClass: "-"` = `""`) |
| `persistence.keep` | `false` | Keep the PVC on `helm uninstall` |
| `mqtt.enabled` / `mqtt.host` / `mqtt.port` | `false` / `""` / `1883` | Home Assistant over MQTT |
| `mqtt.tls` / `mqtt.tlsInsecure` | `false` / `false` | TLS to the broker / skip its verification |
| `mqtt.discoveryPrefix` | `homeassistant` | HA discovery prefix |
| `mqtt.deviceName` | `helix_modem` | Topic and unique-id stem: keep it to keep 1.x entities and history |
| `mqtt.deviceLabel` | `""` | HA device title; empty = vendor + model read from the modem |
| `mqtt.perChannel` | `legacy` | Per-channel sensors: `legacy` (first 4 downstream + all upstream), `all`, `none` |
| `mqtt.username` | `""` | Plain MQTT user name (works with `existingSecret`) |
| `existingSecret` | `""` | Name of your Secret (see above) |
| `extraEnv` | `[]` | Extra container env entries |
| `service.type` / `service.port` | `ClusterIP` / `8080` | Service |
| `httpRoute.*` | off | Gateway API HTTPRoute (`parentRefs`, `hostnames`) |
| `ingress.*` | off | Ingress (`className`, `hosts`, `tls`) |
| `metrics.serviceMonitor.enabled` | `false` | Prometheus Operator ServiceMonitor |
| `metrics.vmServiceScrape.enabled` | `false` | VictoriaMetrics VMServiceScrape |
| `rules.prometheusRule.enabled` / `rules.vmRule.enabled` | `false` | Ship the alert rules |
| `rules.extraGroups` | `[]` | Rule groups appended to the shipped ones |
| `grafanaDashboard.enabled` | `false` | Dashboard ConfigMap for the Grafana sidecar (label `grafana_dashboard: "1"`) |
| `image.tag` / `image.digest` | appVersion / `""` | Pin a digest for reproducible installs |
| `resources` | 20m / 96Mi request, 256Mi limit | No CPU limit on purpose |

The pod runs as uid 10001 with a read-only root filesystem, no capabilities and the
`RuntimeDefault` seccomp profile (Pod Security `restricted`). `values.schema.json` rejects
unknown top-level keys, so a typo fails the install instead of being ignored.

## Verifying the chart

Release charts carry a build provenance attestation:

```sh
gh attestation verify oci://ghcr.io/mzac/charts/rdkb-modem-exporter:2.0.0 --owner mzac
```
