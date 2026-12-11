#!/usr/bin/env bash
# Checks that the version is the same everywhere and that the copied files match the chart's
# originals. No network. `--fix` rewrites the copies (not the versions).
set -euo pipefail
cd "$(dirname "$0")/.."

fix=0
[[ "${1:-}" == "--fix" ]] && fix=1
rc=0
fail() { echo "check-sync: $*" >&2; rc=1; }

CHART=charts/rdkb-modem-exporter

# --- versions ---
ver=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' src/rdkb_modem_exporter/__init__.py)
chart_ver=$(sed -n 's/^version: *"\{0,1\}\([^" ]*\)"\{0,1\}.*/\1/p' "$CHART/Chart.yaml")
app_ver=$(sed -n 's/^appVersion: *"\{0,1\}\([^" ]*\)"\{0,1\}.*/\1/p' "$CHART/Chart.yaml")
tag=$(sed -n 's/^ *newTag: *\(.*\)$/\1/p' deploy/kubernetes/kustomization.yaml)
# the top heading may be "unreleased" (the version being prepared); a tag build must not be
cl=$(sed -n 's/^## \[\([0-9][^]]*\)\].*/\1/p' CHANGELOG.md | head -1)
[[ -n "$ver" ]] || fail "cannot read __version__"
label=$(sed -n 's/^ *io\.hass\.version="\(.*\)".*/\1/p' Dockerfile)
[[ "$label" == "$ver" ]] || fail "Dockerfile io.hass.version $label != $ver"
[[ "$chart_ver" == "$ver" ]] || fail "Chart.yaml version $chart_ver != $ver"
[[ "$app_ver" == "$ver" ]] || fail "Chart.yaml appVersion $app_ver != $ver"
[[ "$tag" == "$ver" ]] || fail "kustomization newTag $tag != $ver"
[[ "$cl" == "$ver" ]] || fail "CHANGELOG top heading $cl != $ver"
if [[ "${GITHUB_REF_TYPE:-}" == "tag" && "${GITHUB_REF_NAME:-}" != "v$ver" ]]; then
  fail "git tag ${GITHUB_REF_NAME:-} != v$ver"
fi
if [[ "${GITHUB_REF_TYPE:-}" == "tag" ]] && grep -q '^## \[[^]]*\] - unreleased' CHANGELOG.md; then
  fail "CHANGELOG heading still says unreleased: set the release date"
fi

# --- copies ---
render_rules() { # kind apiVersion
  printf 'apiVersion: %s\nkind: %s\nmetadata:\n  name: rdkb-modem-exporter\nspec:\n  groups:\n' "$2" "$1"
  sed -n '/^groups:/,$p' "$CHART/files/alerts.yaml" | tail -n +2 | sed 's/^/  /'
}
sync_file() { # expected-content-file target
  if ! cmp -s "$1" "$2"; then
    if ((fix)); then cp "$1" "$2"; echo "fixed $2"; else fail "$2 differs from its source (run scripts/check-sync.sh --fix)"; fi
  fi
}
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
sync_file "$CHART/dashboards/rdkb-modem-exporter.json" deploy/grafana/rdkb-modem-exporter.json
cp "$CHART/files/alerts.yaml" "$tmp/rules.yaml"
sync_file "$tmp/rules.yaml" deploy/alerts/rdkb-modem-exporter.rules.yaml
render_rules VMRule operator.victoriametrics.com/v1beta1 > "$tmp/vmrule.yaml"
sync_file "$tmp/vmrule.yaml" deploy/kubernetes/vmrule.yaml
render_rules PrometheusRule monitoring.coreos.com/v1 > "$tmp/prometheusrule.yaml"
sync_file "$tmp/prometheusrule.yaml" deploy/kubernetes/prometheusrule.yaml

((rc)) || echo "check-sync: ok ($ver)"
exit $rc
