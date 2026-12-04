# observability

The logging (REQ-19) and metrics (REQ-20) stacks of **Chance**, for one small AKS node: **Fluent Bit** ships the JSON logs
of the services to **Loki**, which stores them, and one plain **Prometheus** server scrapes the services' `/metrics`
(ADR-035, ADR-036). There is no code here: the repository is a Helm chart that wraps the official Fluent Bit, Loki and
Prometheus charts, adds NetworkPolicies and a smoke test, and runs the organization's shared pipeline.

## What this repository holds

| Path | What |
|---|---|
| [`helm/charts/`](helm/charts/) | The packaged official charts, committed, so the pipeline needs no network for them |
| [`helm/values.yaml`](helm/values.yaml), [`values-dev.yaml`](helm/values-dev.yaml), [`values-prod.yaml`](helm/values-prod.yaml) | The settings, each with its reason in a comment |
| [`helm/values.schema.json`](helm/values.schema.json) | Refuses a value that would break the contract of the stack |

| Component | Chart (repository) | App version | Image (pinned by tag and digest in `values.yaml`) |
|---|---|---|---|
| Fluent Bit | `fluent-bit` 0.58.3 (`fluent.github.io/helm-charts`) | 5.1.3 | `cr.fluentbit.io/fluent/fluent-bit` |
| Loki | `loki` 21.2.1 (`grafana-community.github.io/helm-charts`) | 3.7.9 | `docker.io/grafana/loki` |
| Prometheus | `prometheus` 29.47.1 (`prometheus-community.github.io/helm-charts`) | 3.16.0 | `quay.io/prometheus/prometheus` (and the config reloader 0.95.2) |

The `loki` chart of `grafana/helm-charts` is now the Grafana Enterprise Logs chart; the Grafana Loki chart continues in
`grafana-community/helm-charts`. Everything runs in the namespace `monitoring`.

## Sizing

**The node** (ADR-039): one Standard_DS2_v2, 7 GiB. About 5.3 GiB is left for Pods after Kubernetes' own reservation
`[assumed: AKS reserved-memory formula, 25 % of the first 4 GiB and 20 % of the next 4 GiB plus the eviction threshold; not read from the
cluster, ADR-039 measures it at M1]`.

| Component | CPU request | Memory request | Memory limit | Disk | Why |
|---|---|---|---|---|---|
| Loki | 50m | 128 Mi | 384 Mi | 2 GiB claim | A single binary at this volume; the 50 MB results cache is inside the process; the Go soft limit is 85 % of the limit |
| Prometheus server (+ reloader) | 50m (+5m) | 96 Mi (+16 Mi) | 384 Mi (+32 Mi) | 2 GiB claim | About 4 000 series are expected `[assumed]`; 30 s scrapes, kept for 3 days or 1 GB, far below the claim |

**Log volume and the 72 hours** `[assumed: estimated line sizes; the line count of the real services is not known]`:
a pino line with the agreed fields is about 300 to 500 bytes. Ordinary use is a few lines a second (about 1 GB a month
uncompressed at 400 bytes and 1 line/s across all services). A load test of 200 requests a second for ten minutes writes 120 000 lines,
about 48 MB; Loki compresses chunks several times over. Three days of the generous case (a load test a day plus ordinary use) are
well under 1 GiB of chunks, so the 2 GiB claim has more than twice the room it needs and is as small as it usefully gets (Azure bills
a disk by size tier, so read the claim in the cost view, not from this number). Retention is `limits_config.retention_period: 72h`,
enforced by Loki's compactor.

## How the services hook in

Nothing in a service needs to know Loki, Prometheus or Fluent Bit.

| What | Convention |
|---|---|
| Logs | One JSON object per line on **stdout** (pino): `level`, `time`, `msg`, **`service`**, **`tenantId`** (where there is one), **`correlationId`**. A line that is not JSON (a stack trace) is kept as text. Nothing is written to a file |
| Metrics | `GET /metrics` on **`METRICS_PORT` 9464**: prom-client 15 defaults plus `http_requests_total` (counter) and `http_request_duration_seconds` (histogram), labels `{method, route, status_code, tenant}` |
| Discovery | Pod annotations `prometheus.io/scrape: "true"`, `prometheus.io/port: "9464"`, `prometheus.io/path: "/metrics"` (nothing else to register) |
| Network | The service chart's NetworkPolicy admits the namespace `monitoring` on the port named `metrics` |

What the stack does with them:

- **Loki labels** (few and stable, because Loki indexes labels only): `namespace`, `app` (the Pod's `app.kubernetes.io/name`, the
  chart name), `tenant` (the JSON field `tenantId`; a line without one has no `tenant` label) and `job`. **`correlationId` is
  not a label**: it is searched in the line (`|= "<id>"`). Rule of thumb: a label gets a handful of values.
- **Prometheus labels**: the metric's own (`method`, `route`, `status_code`, `tenant`) plus `service` (the Pod's chart name, set by
  the scrape job), `namespace` and `pod`. Queries group by `service`.
- **Cost of a label**: every new combination of label values is a new time series. `route` must be the matched route template,
  `tenant` the tenant id, `status_code` the number; never a URL, user id or market id.

## Deploy

The pipeline is the organization's shared workflow (ADR-051, `RSO-ekipa10/.github`, `service-ci-cd.yml`), called by
[`ci-cd.yml`](.github/workflows/ci-cd.yml) with `build-image: false` and `namespace: monitoring`. It runs the chart checks on every pull
request and push. The call passes `deploy: false`, so nothing is installed yet. With deploys on, a push to `main` also logs in to Azure
with OIDC, installs the chart with Helm 4 as release `observability` into `monitoring` with `values-prod.yaml`, runs `helm test` and
rolls the release back when it fails (ADR-047, ADR-048). By hand, the deploy is what the workflow runs:
`helm upgrade --install observability ./helm -n monitoring -f helm/values-prod.yaml --rollback-on-failure --wait --timeout 5m`,
then `helm test observability -n monitoring --timeout 2m --logs`.

**Before the first deploy:**

1. The shared workflow has the input `build-image`, and the namespace `monitoring` exists (created once by hand).
2. In the infrastructure repository: one line `observability = "production"` in `local.deploy_repositories` (the federated credential and the
   Azure variables for this repository) and the `production` environment limited to `main`.

## Follow-ups and open questions

1. **Not run in a cluster.** `helm template` and `kubeconform` pass; the first deploy is the first run in a cluster.
2. **A network policy engine.** The NetworkPolicies of this chart do nothing without one (chosen at cluster creation); check at M1.
3. **Loki's ClusterRole.** The Loki chart creates a ClusterRole with no rules and a ServiceAccount for a memcached that is switched off:
   harmless, noted so nobody searches for what they are for.
4. **Fluent Bit runs as root** with `/var/log` mounted read-write: it must read the root-owned log files and keeps its position file there.
5. **The label `tenant`** is one stream per tenant per service: fine for a handful of tenants. With hundreds, move it to structured metadata.
6. **No backup of the claims**, and no authentication between the components (the NetworkPolicy is the only control). Acceptable for logs and metrics that live three days.
