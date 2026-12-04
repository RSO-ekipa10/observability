#!/usr/bin/env bash
# The values schema must refuse what would break the stack. Every case below is a value that makes "helm template" fail with a
# schema error; the prod values alone must render.
# Run from anywhere: bash scripts/schema-refusals.sh. Exit 0 = the baseline rendered and all 15 values were refused.
set -u
cd "$(dirname "$0")/.." || exit 2
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

chart=helm
base=(--namespace monitoring -f "$chart/values-prod.yaml")
fail=0

if helm template observability "$chart" "${base[@]}" > /dev/null 2> "$tmp/err"; then
  echo "ok   baseline (prod values) renders"
else
  echo "FAIL baseline does not render:"; cat "$tmp/err"; exit 1
fi

# "case|--set argument"
cases=(
  "a password in the values|grafana.adminPassword=hunter2"
  "Grafana as a LoadBalancer|grafana.service.type=LoadBalancer"
  "Grafana with an Ingress|grafana.ingress.enabled=true"
  "Prometheus as a NodePort|prometheus.server.service.type=NodePort"
  "Alertmanager switched on|prometheus.alertmanager.enabled=true"
  "node exporter switched on|prometheus.prometheus-node-exporter.enabled=true"
  "Loki without its claim|loki.singleBinary.persistence.enabled=false"
  "Loki service renamed|loki.fullnameOverride=logs"
  "Prometheus service renamed|prometheus.server.fullnameOverride=prom"
  "Loki with its own tenants|loki.loki.auth_enabled=true"
  "no admin Secret|grafana.admin.existingSecret="
  "a misspelled key of this chart|networkPolcy.enabled=true"
  "a smoke test image without a digest|smokeTest.image=docker.io/library/busybox:1.37.0"
  "an e-mail address that is not one|alerting.emailAddresses[0]=not-an-address"
  "retention that is not a duration|prometheus.server.retention=forever"
)
for c in "${cases[@]}"; do
  name=${c%%|*}
  arg=${c#*|}
  if helm template observability "$chart" "${base[@]}" --set "$arg" > /dev/null 2> "$tmp/err"; then
    echo "FAIL $name: --set $arg was accepted"; fail=1
  elif grep -q -i -E "schema|values don't meet" "$tmp/err"; then
    echo "ok   refused: $name ($(grep -m1 -E "^- at|^- |additional|must|not " "$tmp/err" | head -c 110))"
  else
    echo "FAIL $name: failed, but not with a schema error:"; head -n 3 "$tmp/err"; fail=1
  fi
done
exit "$fail"
