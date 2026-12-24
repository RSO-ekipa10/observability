#!/usr/bin/env bash
# Guards the values schema: each entry of REFUSALS is a value that would break the stack and must make `helm template`
# fail with a schema error, while the prod values on their own render fine.
# Run it from anywhere: bash scripts/schema-refusals.sh. Exit 0 = the baseline rendered and all 24 values were refused.
set -u

cd "$(dirname "$0")/.." || exit 2
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
errors="$scratch/stderr"

render() {
  helm template observability helm --namespace monitoring -f helm/values-prod.yaml "$@" > /dev/null 2> "$errors"
}

# One "description|key=value" per line, as `helm --set` takes it.
REFUSALS='
a password in the values|grafana.adminPassword=hunter2
Grafana as a LoadBalancer|grafana.service.type=LoadBalancer
Grafana with an Ingress|grafana.ingress.enabled=true
Prometheus as a NodePort|prometheus.server.service.type=NodePort
Alertmanager switched on|prometheus.alertmanager.enabled=true
node exporter switched on|prometheus.prometheus-node-exporter.enabled=true
Loki without its claim|loki.singleBinary.persistence.enabled=false
Loki service renamed|loki.fullnameOverride=logs
Prometheus service renamed|prometheus.server.fullnameOverride=prom
Loki with its own tenants|loki.loki.auth_enabled=true
no mounted admin Secret|grafana.extraSecretMounts=null
a typed admin password|grafana.env.GF_SECURITY_ADMIN_PASSWORD=hunter2
a misspelled key of this chart|networkPolcy.enabled=true
a smoke test image without a digest|smokeTest.image=docker.io/library/busybox:1.37.0
a smoke test image without a tag|smokeTest.image=docker.io/library/busybox@sha256:a7dbc319b1438115a207e11930dc4bb3e643dcb3ec0bdd694bb36cd8fad289ec
an e-mail address that is not one|alerting.emailAddresses[0]=not-an-address
retention that is not a duration|prometheus.server.retention=forever
Tempo as a LoadBalancer|tempo.service.type=LoadBalancer
Tempo with a public route|tempo.route.main.enabled=true
Tempo without its claim|tempo.persistence.enabled=false
Tempo service renamed|tempo.fullnameOverride=traces
Tempo image without a digest|tempo.tempo.tag=3.1.2
Tempo without a configuration that switches the usage statistics off|tempo.config=server: {}
traces kept for ever|tempo.tempo.retention=0h
'

if ! render; then
  echo "FAIL baseline does not render:"
  cat "$errors"
  exit 1
fi
echo "ok   baseline (prod values) renders"

status=0
while IFS='|' read -r description override; do
  [ -n "$override" ] || continue
  if render --set "$override"; then
    echo "FAIL $description: --set $override was accepted"
    status=1
  elif grep -q -i -E "schema|values don't meet" "$errors"; then
    reason=$(grep -m1 -E "^- at|^- |additional|must|not " "$errors" | head -c 110)
    echo "ok   refused: $description ($reason)"
  else
    echo "FAIL $description: failed, but not with a schema error:"
    head -n 3 "$errors"
    status=1
  fi
done <<< "$REFUSALS"

exit "$status"
