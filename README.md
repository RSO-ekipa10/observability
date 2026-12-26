# observability

The logs, metrics and traces of **Chance**, for one small AKS node: **Fluent Bit** ships the JSON logs
of the services and of the gateway to **Loki**, which stores them, one plain **Prometheus** server scrapes the services' `/metrics`,
**Tempo** stores the traces the services send, and **Grafana** shows all three (ADR-035, ADR-036, ADR-072). There is no code here: the
repository is a Helm chart that wraps five official charts, adds two ConfigMaps of provisioning files, NetworkPolicies and a smoke test, a compose file with a demo and the checks that keep them
honest, and runs the organization's shared pipeline.

## What this repository holds

| Path | What |
|---|---|
| [`helm/Chart.yaml`](helm/Chart.yaml), [`helm/Chart.lock`](helm/Chart.lock) | The chart `observability` and its five dependencies, each one exact version (below) |
| [`helm/charts/`](helm/charts/) | The five packaged official charts, committed, so the pipeline needs no network for them |
| [`helm/values.yaml`](helm/values.yaml), [`values-dev.yaml`](helm/values-dev.yaml), [`values-prod.yaml`](helm/values-prod.yaml) | The settings, each with its reason in a comment |
| [`helm/values.schema.json`](helm/values.schema.json) | Refuses a value that would break the contract of the stack |
| [`helm/dashboards/`](helm/dashboards/) | Three dashboards: `red-overview.json`, `red-service.json`, `logs.json` (copied into the ConfigMap `chance-dashboards`) |
| [`helm/alerting/rules.yaml`](helm/alerting/rules.yaml) | The ten alert rules (copied into the ConfigMap `chance-alerting`, with the contact point and the policy of [`templates/alerting.yaml`](helm/templates/alerting.yaml)) |
| [`helm/templates/`](helm/templates/) | The two ConfigMaps, the five NetworkPolicies and the `helm test` smoke test ([`tests/smoke-test.yaml`](helm/templates/tests/smoke-test.yaml)) |
| [`compose.yaml`](compose.yaml), [`demo/`](demo/) | The same five components for a local run, with a demo service that makes logs, metrics and traces |
| [`scripts/`](scripts/) | `schema-refusals.sh` (the values schema must refuse 24 values), `alert-rules.py` (tries the alert queries with `promtool`), `gateway-log-check.py` (tries the masking of the gateway's log with the real Fluent Bit) and `cluster-chain-check.py` (turns the rendered Fluent Bit configuration into one that runs against a Loki, to try the labels) |
| [`.github/`](.github/) | The pipeline (the shared workflow with `build-image: false`, plus the checks of this stack in [`chart-ci.yml`](.github/workflows/chart-ci.yml)) and CODEOWNERS |

| Component | Chart (repository) | App version | Image (pinned by tag and digest in `values.yaml`) |
|---|---|---|---|
| Fluent Bit | `fluent-bit` 0.58.3 (`fluent.github.io/helm-charts`) | 5.1.3 | `cr.fluentbit.io/fluent/fluent-bit` |
| Loki | `loki` 21.2.1 (`grafana-community.github.io/helm-charts`) | 3.7.9 | `docker.io/grafana/loki` |
| Prometheus | `prometheus` 29.47.1 (`prometheus-community.github.io/helm-charts`) | 3.16.0 | `quay.io/prometheus/prometheus` (and the config reloader 0.95.2) |
| Grafana | `grafana` 14.4.1 (`grafana-community.github.io/helm-charts`) | 13.3.1 | `docker.io/grafana/grafana:13.3.1-distroless` |
| Tempo | `tempo` 3.2.2 (`grafana-community.github.io/helm-charts`) | 3.1.2 | `docker.io/grafana/tempo` |

Why these repositories: the `loki` chart of `grafana/helm-charts` is now the Grafana Enterprise Logs chart, and its `grafana`
and `tempo` charts are marked deprecated; all three continue in `grafana-community/helm-charts`. All five are the
newest stable versions of the day they were chosen (if a fresh patch proves bad, pin the one before, see "Update a chart").
Everything runs in the namespace `monitoring`.

## Sizing

**The node** (ADR-039): one Standard_DS2_v2, 7 GiB. About 5.3 GiB is left for Pods after Kubernetes' own reservation
(estimated with the AKS reserved-memory formula, 25 % of the first 4 GiB and 20 % of the next 4 GiB plus the eviction threshold;
not read from the cluster, where ADR-039 has it measured).

**What is already there** (memory requests in the `helm/values.yaml` of the other repositories): identity (Keycloak) 768 Mi,
market-data 128 Mi, audit, markets, trading, market-maker, payments, tenants and the broker 96 Mi each, payment-provider 64 Mi,
the gateway's token proxy 32 Mi, web 16 Mi: **1 680 Mi**. PostgreSQL and Traefik are not in a repository yet; **512 Mi** for both
is an estimate.

**What this stack asks for:**

| Component | CPU request | Memory request | Memory limit | Disk | Why |
|---|---|---|---|---|---|
| Fluent Bit (one Pod per node) | 25m | 16 Mi | 96 Mi | none (on the node, in `/var/log`: a position file, and while Loki is away up to 100 MB of unsent chunks) | 21 MiB in use in the demo (which reads no files and has no Kubernetes filter, so the cluster's figure may differ); of a backlog at most 8 chunks (about 2 MB each) are held in memory; the limit allows a burst of lines |
| Loki | 50m | 128 Mi | 384 Mi | 2 GiB claim | 86 to 92 MiB in use in the demo at 4 lines a second; a single binary at this volume; the 50 MB results cache is inside the process; the Go soft limit is 85 % of the limit |
| Prometheus server (+ reloader) | 50m (+5m) | 96 Mi (+16 Mi) | 384 Mi (+32 Mi) | 2 GiB claim | 50 MiB in use in the demo with 1 100 series (15 s scrapes), about 4 000 are estimated for the services; 30 s scrapes, kept for 3 days or 1 GB, far below the claim |
| Grafana | 50m | 256 Mi | 512 Mi | none | 371 MiB in use in the demo with the plugin preinstall disabled (Grafana 13 otherwise downloads 16 bundled plugins at start, which takes it to 419 to 440 MiB); more than the request, 140 MiB under the limit; everything is provisioned and its sqlite file lives in an emptyDir |
| Tempo | 50m | 192 Mi | 512 Mi | 2 GiB claim | **Estimate.** Version 3.1.2 run outside a container: 156 to 341 MiB in use with 16 spans a second, right after a load of about 800 spans a second; the Go soft limit is 85 % of the limit |
| **Sum** | 230m | **704 Mi** | 1 920 Mi | 6 GiB | |

Total requests with what is already there: 1 680 + 512 + 704 = **2 896 Mi of about 5.3 GiB** (about 53 %), so the stack fits on one
node with room for the services' growth. The limits add up to more than that on purpose: a limit is a ceiling that costs nothing
until used, and all of them are never reached together. The ADR estimates (Loki 256-600 Mi, Prometheus 256-512 Mi) were
estimates too. The "in use" figures (except Tempo's) are `docker stats` of the local demo ([Run locally](#run-locally)) with the same memory limits, about
five minutes after the start, 8 requests and 4 log lines a second; CPU was under 5 % of a core for each. The real use of every
component is measured on the cluster (ADR-039), and a request here moves if it is far off.

**Log volume and the 72 hours** (estimated: the line sizes are guesses and the line count of the real services is not known):
a pino line with the agreed fields is about 300 to 500 bytes. Ordinary use is a few lines a second (about 1 GB a month
uncompressed at 400 bytes and 1 line/s across all services). A load test of 200 requests a second for ten minutes writes 120 000 lines,
about 48 MB; Loki compresses chunks several times over. Three days of the generous case (a load test a day plus ordinary use) are
well under 1 GiB of chunks, so the 2 GiB claim has more than twice the room it needs and is as small as it usefully gets (Azure bills
a disk by size tier, so read the claim in the cost view, not from this number). Retention is `limits_config.retention_period: 72h`,
enforced by Loki's compactor.

**Trace volume** (estimated too): the demo's small spans took about 75 bytes each on disk. With 300 bytes for a real span and 10 spans a
request, the same load test writes 1.2 million spans, about 360 MB, so three of them in three days fit the 2 GiB claim about twice.
Tempo has no limit by size, only the retention (`tempo.tempo.retention: 72h`) and a ceiling of 4 MB of spans a second; watch the claim
when a load test runs longer: `kubectl get --raw /api/v1/nodes/<node>/proxy/stats/summary` shows how full it is. On a full claim Tempo cannot
delete old traces either. Enlarge the claim, or delete it together with the Pod; the traces are lost then.

## Open Grafana

There is no Ingress and no public address: Grafana is a ClusterIP Service, opened from a laptop with access to the cluster:

```bash
kubectl port-forward -n monitoring svc/grafana 3000:80      # then http://localhost:3000
```

Log in as `admin` with the password from the organization secret `OBSERVABILITY_ENV` (the pipeline puts it into the Secret
`observability-env`, never prints it, and no file here holds it). Grafana reads it from that Secret, mounted as a file, when it
starts, so after a change of the Secret restart it (`kubectl rollout restart deployment/grafana -n monitoring`). To read it back: `kubectl get secret observability-env -n monitoring
-o jsonpath='{.data.admin-password}'` (base64). The datasources `Prometheus` (the default), `Loki` and `Tempo` are provisioned. The dashboards are in the
folder **Chance**: `RED overview` (all services side by side), `RED of one service` (pick a service, filter by tenant and route; durations cover all tenants) and
`Logs` (filter by namespace, service and tenant, type a correlation id; the namespace `gateway` holds Traefik and the token proxy). Prometheus, Loki and Tempo can also be reached the same way
(`svc/prometheus-server` 9090:80, `svc/loki` 3100, `svc/tempo` 3200) for a raw query.

**From a log line to its trace and back.** A log line with a `trace_id` has the link *Trace* in its details; from a span, *Logs for
this span* shows the log lines of the same trace in the namespace `prod`, five minutes around the span. Without a log line: Explore >
Tempo, for example `{resource.service.name="payments" && duration>1s}`.

## How the services hook in

Nothing in a service needs to know Loki, Prometheus or Fluent Bit. Only for traces it gets an address, and without one it sends none.

| What | Convention |
|---|---|
| Logs | One JSON object per line on **stdout** (pino): `level`, `time`, `msg`, **`service`**, **`tenantId`** (where there is one), **`correlationId`**, **`trace_id`** (32 hex digits, in a request with a trace). A line that is not JSON (a stack trace) is kept as text. Nothing is written to a file |
| Metrics | `GET /metrics` on **`METRICS_PORT` 9464**: prom-client 15 defaults plus `http_requests_total` (counter) and `http_request_duration_seconds` (histogram), labels `{method, route, status_code}`; the counter also has `tenant` |
| Traces | **`OTEL_EXPORTER_OTLP_ENDPOINT=http://tempo.monitoring:4318`**, OTLP over HTTP (`OTEL_EXPORTER_OTLP_PROTOCOL` `http/protobuf` or `http/json`; the SDK adds `/v1/traces` to the address). There is no gRPC port 4317. No tokens, SQL values or addresses in spans |
| Discovery | Pod annotations `prometheus.io/scrape: "true"`, `prometheus.io/port: "9464"`, `prometheus.io/path: "/metrics"` (nothing else to register) |
| Network | The service chart's NetworkPolicy admits the namespace `monitoring` on the port named `metrics`. In the other direction only the namespace `prod` may send to Tempo, and only to port 4318; a service whose own policy limits egress has to allow the namespace `monitoring` on that port |

**Who serves metrics.** All eight application services: audit, market-data, market-maker, markets, payment-provider, payments, tenants and
trading. Each has the port, the annotations and the rule for `monitoring` in its chart, and counters of its own that its README lists.
Requests that Fastify itself refuses, before any route sees them (`400`, `414`), are counted by markets, trading, market-data and
market-maker only.

The row **Saturation** of `RED of one service` reads these as well. A panel stays empty while nothing serves its series.

| Series | Served by | Panel |
|---|---|---|
| `nats_consumer_num_pending`, `_num_ack_pending`, `_num_redelivered` | the exporter in the broker's Pod; a durable consumer's name starts with its service's name, which the panel filters by | JetStream backlog per durable consumer |
| `nodejs_eventloop_lag_p99_seconds` | prom-client's default metrics | Event-loop lag, 99th percentile |
| `db_pool_connections{state="total"\|"idle"}`, `db_pool_waiting_clients` | the services' shared metrics module, in the services that have a database | Database pool: in use and waiting |
| `graphql_errors_total{code}` | market-data, every code from 0 on | GraphQL errors per second by code |

What the stack does with them:

- **Which logs**: Fluent Bit reads the Pods of the namespaces `prod`, `gateway` and `monitoring`. In `gateway`, Traefik writes its
  log and access log as JSON; the token proxy writes plain text, so its lines have no fields and are found by searching the
  text. While Loki is away Fluent Bit keeps the unsent chunks on the node and retries.
- **What is taken out of the access log**: an invite code or the id of a payment page works for whoever reads it, so a path is
  stored as `/v1/invites/:hidden/accept` or `/checkout/:hidden`, and any other segment of 16 characters or more that is no UUID
  and no file name is hidden too. The visitors' addresses are dropped, also from the
  messages of Traefik's own log, and a line of Traefik that was cut (so it is no JSON) is stored as `:hidden`.
  `scripts/gateway-log-check.py` tries these cases with the real Fluent Bit.
- **Loki labels** (few and stable, because Loki indexes labels only): `namespace`, `app` (the Pod's `app.kubernetes.io/name`, the
  chart name), `tenant` (the JSON field `tenantId`; a line without one has no `tenant` label) and `job`. **`correlationId` is
  not a label**: it is searched in the line (`|= "<id>"`). Rule of thumb: a label gets a handful of values.
- **Traces**: Tempo keeps every trace it gets, for three days like the logs; there is no collector and no sampling (ADR-072). The
  gateway sends none, so a trace begins at the first service.
- **Prometheus labels**: the metric's own (`method`, `route`, `status_code`, and on the counter `tenant`) plus `service` (the Pod's chart name, set by
  the scrape job), `namespace` and `pod`. Queries group by `service`.
- **Traefik and Keycloak** do not use the two names above. The bottom row of `RED overview` reads `traefik_entrypoint_requests_total`
  and `traefik_entrypoint_request_duration_seconds` (the edge) and `http_server_requests_seconds_count` (the identity service). The
  row ignores the `Service` and `Tenant` pickers, and the error-rate alert does not cover these two.
- **Cost of a label**: every new combination of label values is a new time series. `route` must be the matched route template,
  `tenant` the tenant id, `status_code` the number; never a URL, user id or market id.
  The histogram goes without `tenant`, because each tenant would repeat all of its buckets; durations are read per route for
  all tenants. (A service that still sends the label is summed the same way.)

## Alerts

Grafana's unified alerting evaluates ten provisioned rules every minute ([`helm/alerting/rules.yaml`](helm/alerting/rules.yaml)):

| Rule | Query | Fires when |
|---|---|---|
| **WithdrawalFailed in the logs** | Loki: `sum(count_over_time({namespace="prod"} \|= "WithdrawalFailed" [5m]))` | at least one such line in the last 5 minutes, at once (`for: 0s`); no line is the normal case (no data counts as OK) |
| **A service answers with errors** | Prometheus: the 5xx share of `http_requests_total` per service over 5 minutes, for services that take more than 0.05 requests a second | above 5 % for 2 minutes |

`WithdrawalFailed` is the event that payments publishes when a payout fails and the credits are refunded. The first rule fires on any
line of the namespace `prod` that names it, so it depends on a service logging the event's name or type at a level that is not
filtered out (a consumer's info line carrying the event type is enough; a log level of `warn` would hide it), and a redelivered event fires it
again. **Open**: payments should log one `warn` line naming `WithdrawalFailed` when it settles a failed payout, which removes that
dependency. The rule watches `{namespace="prod"}` only: Grafana's own lines are in `monitoring`, so the alert cannot fire on itself, and
its label `service: payments` names the owner of the event, not the service that logged the line. The matching lines are also the last
panel of the dashboard `Chance / Logs`, without waiting for the rule.

Six more rules watch the broker, GraphQL and the creation of tenants, and two the request objective below (all Prometheus):

| Rule | Fires when | What it means, and what to look at first |
|---|---|---|
| **The broker is down** | the exporter's `nats_server_total_streams` is missing or its scrape fails (`up` is 0) for 2 minutes | events wait in the services' outboxes: the broker's Pod, then its log lines. It also fires while no broker is deployed |
| **JetStream storage is filling up** | the streams hold more than 80 % of the storage limit for 5 minutes | at the limit every publish is refused: which stream is large, and its `max_age` |
| **A consumer backlog keeps growing** | a durable consumer has more than 10 messages pending and the number rises (`deriv` over 10 minutes), for 10 minutes | a handler is too slow or keeps failing: redelivered messages, then that service's log lines |
| **GraphQL answers internal errors** | `graphql_errors_total{code="internal_error"}` grew in the last 5 minutes | a bug or a failing dependency: the correlation id in `Chance / Logs`, in the log lines of market-data |
| **Many tenants are being created** | more than 10 in an hour | for the platform admin: who creates them (log lines of tenants); creation can be paused |
| **Many tenant creations are refused** | more than 20 refusals in an hour | the label `reason` of `tenant_creation_refused_total`: a script trying, or a limit set too low |

The queries are tried with `promtool` on made-up series on every pull request ([`scripts/alert-rules.py`](scripts/alert-rules.py),
cases in [`scripts/alert-rules.test.yaml`](scripts/alert-rules.test.yaml)).

**Contact point.** One e-mail contact point `chance-alerts` with the addresses of `alerting.emailAddresses` (a placeholder, not a secret)
and one notification policy: grouped by alert name and service, first notification after 30 s, repeated every 4 hours. Grafana has **no
SMTP server configured** (`smtp.enabled: false`), so a notification cannot be sent, and an alert is visible as *Firing* under
Alerting > Alert rules (the compose demo shows both rules firing, see "Run locally"). **To e-mail**: set `grafana.grafana.ini.smtp.enabled: true`, `host` and `from_address` in `values-prod.yaml`,
add `smtp-user=` and `smtp-password=` lines to the organization secret `OBSERVABILITY_ENV` (the pipeline turns them into keys of the
Secret `observability-env`, which Grafana reads when they exist) and set the real addresses in `alerting.emailAddresses`. No credential is
in any values file.

## Request objective

**99 % of the requests through the gateway succeed within one second, over 30 days.** A request is good when Traefik answered
it with a status below 500 and in at most 1 s; a 4xx is the caller's mistake, not a failure. Measured on the entry points
`web` and `websecure`, from Traefik's `traefik_entrypoint_request_duration_seconds` (its `_count` for all requests, the
bucket `le="1.0"` without the 5xx codes for the good ones).

**The 30-day figure is not measured**: Prometheus keeps three days. What is watched is the burn rate, the share of requests
that are not good divided by the allowed 1 %: at 1 the budget lasts exactly the 30 days.

| Alert | Burn rate above | Over | Severity |
|---|---|---|---|
| **The error budget is burning fast** | 14.4 | 1 hour and 5 minutes | critical |
| **The error budget is burning** | 6 | 6 hours and 30 minutes | warning |

The rates count requests, not time, so hours with the cluster off do not dilute them. Without traffic there is no alert, nor
with fewer than 100 requests in the long window. A gateway that is down counts no request and is not seen here. The row at
the bottom of `RED overview` shows the good requests of the last 6 hours and the burn rate.

**Needs a bucket at 1 s.** Traefik's default buckets are 0.1, 0.3, 1.2 and 5 s. The gateway has to set
`metrics.prometheus.buckets: "0.1,0.3,1,1.2,5"` in its Traefik values; until then the two panels stay empty and the two
alerts stay quiet. (Traefik writes `le="1"`, which Prometheus 3 stores as `le="1.0"`.) Set it before the first
deploy: on a Traefik that already has traffic, the older requests count as slow and the alerts fire for up to half an hour.

## Run locally

```bash
docker compose up -d                      # Grafana http://localhost:3000 (no login, this machine only), Prometheus :9090, Loki :3100, Tempo :3200
DEMO_ERROR_RATE=0.3 docker compose up -d  # 30 % of the demo's requests fail: the error, GraphQL and budget alerts fire within minutes
docker compose down -v                    # stops everything and deletes the stored logs, metrics and traces
```

The five images are the pins of the chart (tag and digest) with the chart's memory limits. The demo service
([`demo/service/server.py`](demo/service/server.py), Python standard library, nothing to build) stands in for a Chance service: it
writes JSON lines with `tenantId`, `correlationId` and `trace_id`, serves `/metrics` with the two agreed metric names, sends a trace of two spans for every request, has two tenants and four
routes, made-up values for the saturation row, a slow tail on `POST /v1/orders`, and logs a `WithdrawalFailed` line every 90 seconds, so the alerts for errors and withdrawals can be seen firing.
Its stdout reaches Fluent Bit through Docker's `fluentd` logging driver (the cluster tails files instead; the labels are built the
same way) and Fluent Bit ships it to Loki. Grafana loads the dashboards and alert rules of the chart (`helm/dashboards`,
`helm/alerting`), so what the demo shows is what the cluster gets.

**A real service instead of the demo.** Start it with its own compose file and add `logging: {driver: fluentd, options:
{fluentd-address: "127.0.0.1:24224", fluentd-async: "true", tag: chance}}` to its service, uncomment the second target in
[`demo/prometheus.yml`](demo/prometheus.yml) (`host.docker.internal:9464`, with the chart name as `service`) and stop `demo-service`.
The `service` field of its log lines becomes the label `app`. For its traces set `OTEL_EXPORTER_OTLP_ENDPOINT` to `http://127.0.0.1:4318`,
or to `http://host.docker.internal:4318` when it runs in a container (Docker Desktop).

**Try the cluster's Fluent Bit labels against a Loki.** `scripts/cluster-chain-check.py` turns the rendered Fluent Bit ConfigMap into a configuration
without Kubernetes: `helm template observability helm -f helm/values-dev.yaml --show-only charts/fluent-bit/templates/configmap.yaml | python3 scripts/cluster-chain-check.py [loki-host] > fluent-bit.conf`.

## One documented optimization based on the metrics

The collected metrics are used to make something faster, and the gain is shown. This needs real traffic, so it
is done after the first deploy and written into this section (what was measured, what changed, the measurement after). The method:

1. **Generate load.** A k6 (or `hey`) script against the gateway at a fixed rate (for example 20 requests a second for 10 minutes, two
   tenants), the same before and after. Note the start and end time.
2. **Find the slowest thing.** Dashboard `RED of one service`, each service in turn, range = the test: the table *Slowest routes* is the
   95th percentile per route over the range, the panel *Duration* shows p50, p95 and p99. Pick the route with the worst p95 **and** a
   real share of the traffic; a slow route nobody calls is not worth it. Read *Errors* by route too (a high p95 that comes from a timeout
   on a dependency is a different problem) and the memory and CPU row of the overview (a Pod near its limit throttles).
3. **Find where the time goes.** Dashboard `Logs`, same range, the service and one slow request (`responseTime`): the link *Trace* of its
   log line shows which calls it made and how long each took. Look for the same query repeated per row (N+1), a call in a loop, a
   missing index (`EXPLAIN` on the statement) or a synchronous call that could be an event.
4. **Change one thing**, in one pull request whose description names the metric it moves: a missing index on the ledger or a read
   model, an HTTP call replaced by a local copy of the data, a connection pool size, a cache on a read route, or a request or limit that
   throttles the Pod (CPU throttling shows as a flat p95 under load).
5. **Measure again** with the same load and the same range length; record the numbers and attach the two dashboard screenshots.
6. **Write it here**: route, p95 and p99 before and after, the error share, the change, the commit. Until then this section is the
   method only and the optimization is not done.

## Deploy

The pipeline is the organization's shared workflow (ADR-051, `RSO-ekipa10/.github`, `service-ci-cd.yml`), called by
[`ci-cd.yml`](.github/workflows/ci-cd.yml) with `build-image: false` and `namespace: monitoring`. It runs the chart checks on every pull
request and push, and `chart-ci.yml` adds the check `chart-rules / test`: the five charts pinned and vendored, strict lint, the renders
against the Kubernetes schemas, the 24 refusals of the values schema, the masking of the gateway's access log, valid provisioning files, and the rules of the stack (ClusterIP only,
no Secret in the render, exactly five workloads). A push to `main` starts the pipeline only after these passed.
The call passes `deploy: false`, so nothing is installed yet. With deploys on, a push to `main` also logs in to Azure
with OIDC, creates the Secret `observability-env` from the organization secret `OBSERVABILITY_ENV`, installs the chart with Helm 4
as release `observability` into `monitoring` with `values-prod.yaml`, runs `helm test` and rolls the release back when it fails
(ADR-047, ADR-048). By hand, the deploy is what the workflow runs:
`helm upgrade --install observability ./helm -n monitoring -f helm/values-prod.yaml --rollback-on-failure --wait --timeout 5m`,
then `helm test observability -n monitoring --timeout 2m --logs`.

**Before the first deploy:**

1. The namespace `monitoring` is created once by hand, and the organization secret `OBSERVABILITY_ENV` holds the lines `admin-user=admin` and
   `admin-password=<a long random password>`. Without the Secret Grafana's Pod cannot start and the deploy rolls back.
2. In the infrastructure repository: one line `observability = "production"` in `local.deploy_repositories` (the federated credential and the
   Azure variables for this repository) and the `production` environment limited to `main`.
3. The first pull of the Grafana image is large (about 2 GB on disk): on a small node the first rollout may outlast the 5 minutes of
   `--timeout`. If it rolls back for that reason, start the Pod once to pull the image, or raise the timeout for the first run.

## Update a chart

Charts are updated by hand: find the new stable version in the repository index (`<repository>/index.yaml`, the newest entry that is
not a pre-release), set the exact version in `helm/Chart.yaml`, run `helm dependency update helm` once, commit `helm/charts/` and
`helm/Chart.lock`, raise the chart `version`, and move the image tag and digest in `helm/values.yaml` to the new app version (`docker
pull`, then the digest from `docker image inspect`). Read the chart's changelog first: the Loki and Grafana charts have breaking changes
between majors. The pipeline fails when a vendored chart does not match `Chart.yaml` or the lock.

## Follow-ups and open questions

1. **Not run in a cluster.** `helm template` and `kubeconform` pass; the first deploy is the first run in a cluster.
2. **A network policy engine.** The NetworkPolicies of this chart do nothing without one (chosen at cluster creation); confirm which one the cluster has.
3. **Grafana's e-mail.** Decide whether alerts go to an address (needs an SMTP server) or stay as visible alert state. **Open question for the team.**
4. **Loki's ClusterRole.** The Loki chart creates a ClusterRole with no rules and a ServiceAccount for a memcached that is switched off:
   harmless, noted so nobody searches for what they are for.
5. **Fluent Bit runs as root** with `/var/log` mounted read-write: it must read the root-owned log files and keeps its position file and its buffer there.
6. **The label `tenant`** is one stream per tenant per service: fine for a handful of tenants. With hundreds, move it to structured metadata.
7. **The bottom row of `RED overview`** (Traefik, Keycloak) has not been checked against a scrape in a cluster; look at it at the
   first deploy.
8. **No backup of the claims**, and no authentication between the components (the NetworkPolicy is the only control). Acceptable for logs, metrics and traces that live three days.
9. **Tempo has not run in a container or a cluster.** Its memory and its disk use above are estimates; measure both once the services send.
10. **Tempo logs an error when it has nothing to do**: `error calling scheduler ... no jobs found`, two lines about every 15 seconds
    after a start and later about once a minute. Harmless; it asks itself for compaction work.
11. **The gateway's own traces are off**, because Traefik takes over a trace id from outside before anything can remove it
    ([traefik/traefik#14602](https://github.com/traefik/traefik/issues/14602)). When they are switched on, the policy `tempo-traces` has to
    admit the namespace `gateway` too.
