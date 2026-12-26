"""Demo service for compose.yaml: logs, metrics and traces in the format the Chance services agreed on.

Logs: one JSON object per line on stdout (pino style): level (30 info, 40 warn, 50 error), time in epoch milliseconds,
service, msg, and tenantId, correlationId and trace_id where a request has them.
Metrics: GET /metrics on METRICS_PORT, http_requests_total and http_request_duration_seconds with the labels method,
route and status_code, the counter also with tenant.
Traces: two spans a request (the request and a query inside it), sent as OTLP over HTTP to OTEL_EXPORTER_OTLP_ENDPOINT;
without that setting none.

The traffic is random: DEMO_RATE requests a second over two tenants and four routes, DEMO_ERROR_RATE of them answered
with 500, POST /v1/orders with a slow tail. Every DEMO_WITHDRAWAL_FAILED_EVERY seconds a WithdrawalFailed line is logged.
For the saturation row it also serves the event-loop lag, the database pool gauges, GraphQL errors by code and the
broker's series, with made-up values.
The same requests are counted as the gateway's Traefik counts them, with a latency bucket at 1 s, for the request
objective.
Standard library only.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
import random
import threading
import time
import urllib.request
import uuid

PORT = int(os.environ.get("METRICS_PORT", "9464"))
SERVICE = os.environ.get("DEMO_SERVICE", "demo-service")
ERROR_RATE = float(os.environ.get("DEMO_ERROR_RATE", "0.02"))
RATE = float(os.environ.get("DEMO_RATE", "8"))
FAILED_EVERY = float(os.environ.get("DEMO_WITHDRAWAL_FAILED_EVERY", "90"))
OTLP_ENDPOINT = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").rstrip("/")

BUCKETS = [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10]  # prom-client's default buckets
EDGE_BUCKETS = [0.1, 0.3, 1, 1.2, 5]  # the gateway's Traefik, with the bucket the request objective needs
TENANTS = ["tenant-a", "tenant-b"]
# method, route template, median seconds
ROUTES = [
    ("GET", "/v1/markets", 0.020),
    ("GET", "/v1/markets/:id", 0.015),
    ("POST", "/v1/orders", 0.060),
    ("GET", "/v1/portfolio", 0.030),
]

lock = threading.Lock()
requests = {}  # (method, route, status_code, tenant) -> count
durations = {}  # (method, route, status_code) -> {"n": requests, "sum": seconds, "buckets": cumulative counts}
edge = {}  # (code, method) -> like durations
graphql_errors = {"bad_user_input": 0, "internal_error": 0}  # code -> count; both exist from the start
spans = []  # finished and not sent yet


def log(level, msg, tenant=None, correlation_id=None, **fields):
    line = {"level": level, "time": int(time.time() * 1000), "service": SERVICE, "msg": msg}
    if tenant is not None:
        line["tenantId"] = tenant
    if correlation_id is not None:
        line["correlationId"] = correlation_id
    line.update(fields)
    print(json.dumps(line, separators=(",", ":")), flush=True)


def observe(method, route, status, tenant, seconds):
    with lock:
        key = (method, route, status, tenant)
        requests[key] = requests.get(key, 0) + 1
        add(durations, (method, route, status), BUCKETS, seconds)
        add(edge, (status, method), EDGE_BUCKETS, seconds)


def add(histogram, key, bounds, seconds):
    s = histogram.setdefault(key, {"n": 0, "sum": 0.0, "buckets": [0] * len(bounds)})
    s["n"] += 1
    s["sum"] += seconds
    for i, upper in enumerate(bounds):
        if seconds <= upper:
            s["buckets"][i] += 1


def histogram_lines(name, lab, bounds, s):
    out = ['%s_bucket{%s,le="%s"} %d' % (name, lab, upper, n) for upper, n in zip(bounds, s["buckets"])]
    out.append('%s_bucket{%s,le="+Inf"} %d' % (name, lab, s["n"]))
    out.append("%s_sum{%s} %.6f" % (name, lab, s["sum"]))
    out.append("%s_count{%s} %d" % (name, lab, s["n"]))
    return out


def record_trace(method, route, status, seconds):
    """Queues the spans of a request that ends now and returns its trace id."""
    trace_id, request_id = os.urandom(16).hex(), os.urandom(8).hex()
    end = time.time_ns()
    start = end - int(seconds * 1e9)

    def span(span_id, name, kind, begin, finish, **more):
        return {"traceId": trace_id, "spanId": span_id, "name": name, "kind": kind,
                "startTimeUnixNano": str(begin), "endTimeUnixNano": str(finish), **more}

    request = span(request_id, "%s %s" % (method, route), 2, start, end,
                   attributes=[{"key": "http.route", "value": {"stringValue": route}},
                               {"key": "http.response.status_code", "value": {"intValue": str(status)}}],
                   status={"code": 2 if status >= 500 else 0})
    query = span(os.urandom(8).hex(), "SELECT", 3, start + (end - start) // 5, end - (end - start) // 5,
                 parentSpanId=request_id)
    with lock:
        spans.extend([request, query])
    return trace_id


def send_traces():
    resource = {"attributes": [{"key": "service.name", "value": {"stringValue": SERVICE}}]}
    while True:
        time.sleep(2)
        with lock:
            batch = spans[:]
            spans.clear()
        if not batch:
            continue
        body = json.dumps({"resourceSpans": [{"resource": resource, "scopeSpans": [{"spans": batch}]}]}).encode()
        try:
            urllib.request.urlopen(urllib.request.Request(
                OTLP_ENDPOINT + "/v1/traces", body, {"Content-Type": "application/json"}), timeout=5).close()
        except OSError:
            pass  # Tempo is still starting; a demo may lose these


def render_metrics():
    out = ["# TYPE http_requests_total counter"]
    with lock:
        for (method, route, status, tenant), n in sorted(requests.items()):
            out.append('http_requests_total{%s,tenant="%s"} %d' % (labels((method, route, status)), tenant, n))
        out.append("# TYPE http_request_duration_seconds histogram")
        for key, s in sorted(durations.items()):
            out += histogram_lines("http_request_duration_seconds", labels(key), BUCKETS, s)
        out.append("# TYPE traefik_entrypoint_requests_total counter")
        out.append("# TYPE traefik_entrypoint_request_duration_seconds histogram")
        for (code, method), s in sorted(edge.items()):
            lab = 'code="%s",entrypoint="websecure",method="%s",protocol="http"' % (code, method)
            out.append("traefik_entrypoint_requests_total{%s} %d" % (lab, s["n"]))
            out += histogram_lines("traefik_entrypoint_request_duration_seconds", lab, EDGE_BUCKETS, s)
        out.append("# TYPE graphql_errors_total counter")
        out += ['graphql_errors_total{code="%s"} %d' % item for item in sorted(graphql_errors.items())]
    out += saturation_metrics()
    return ("\n".join(out) + "\n").encode()


def saturation_metrics():
    busy = random.randint(1, 8)
    durable = 'stream_name="DEMO",consumer_name="%s"' % SERVICE
    return [
        "# TYPE nodejs_eventloop_lag_p99_seconds gauge",
        "nodejs_eventloop_lag_p99_seconds %.4f" % random.uniform(0.01, 0.03),
        "# TYPE db_pool_connections gauge",
        'db_pool_connections{state="total"} 10',
        'db_pool_connections{state="idle"} %d' % (10 - busy),
        "# TYPE db_pool_waiting_clients gauge",
        "db_pool_waiting_clients %d" % (busy == 8),
        "# TYPE nats_server_total_streams gauge",  # missing, the broker counts as down
        "nats_server_total_streams 1",
        "# TYPE nats_server_max_storage gauge",
        "nats_server_max_storage 1073741824",
        "# TYPE nats_stream_total_bytes gauge",
        'nats_stream_total_bytes{stream_name="DEMO"} 1048576',
        "# TYPE nats_consumer_num_pending gauge",
        "nats_consumer_num_pending{%s} %d" % (durable, random.randint(0, 5)),
        "# TYPE nats_consumer_num_ack_pending gauge",
        "nats_consumer_num_ack_pending{%s} %d" % (durable, random.randint(0, 3)),
        "# TYPE nats_consumer_num_redelivered gauge",
        "nats_consumer_num_redelivered{%s} 0" % durable,
    ]


def labels(key):
    method, route, status = key
    return 'method="%s",route="%s",status_code="%s"' % (method, route, status)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/metrics":
            self.send_error(404)
            return
        body = render_metrics()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass  # the scrapes are not worth a log line


def request_loop():
    next_failed = time.time() + FAILED_EVERY if FAILED_EVERY > 0 else math.inf
    while True:
        time.sleep(random.expovariate(RATE))
        tenant = random.choice(TENANTS)
        method, route, median = random.choice(ROUTES)
        correlation_id = str(uuid.uuid4())
        seconds = random.lognormvariate(math.log(median), 0.5)
        if route == "/v1/orders" and random.random() < 0.15:
            seconds += random.uniform(0.4, 1.2)
        if random.random() < ERROR_RATE:
            status = 500
        else:
            status = 404 if random.random() < 0.01 else 200
        observe(method, route, str(status), tenant, seconds)
        if status != 200:
            with lock:
                # internal errors only in a run that is meant to fail, so the default run stays quiet
                graphql_errors["internal_error" if status == 500 and ERROR_RATE >= 0.1 else "bad_user_input"] += 1

        detail = {"method": method, "route": route, "statusCode": status, "responseTime": round(seconds * 1000)}
        if OTLP_ENDPOINT:
            detail["trace_id"] = record_trace(method, route, status, seconds)
        if status >= 500:
            log(50, "request failed", tenant, correlation_id, **detail)
        elif random.random() < 0.3:
            log(30, "request completed", tenant, correlation_id, **detail)
        if random.random() < 0.05:
            log(30, "health check")  # no tenant, like a probe
        if time.time() >= next_failed:
            log(40, "WithdrawalFailed: payout declined, credits refunded", tenant, correlation_id,
                service="payments",  # the alert rule reads only the lines of payments
                event="WithdrawalFailed", withdrawalId=str(uuid.uuid4()))
            next_failed = time.time() + FAILED_EVERY


if __name__ == "__main__":
    log(30, "listening on %d" % PORT)
    threading.Thread(target=request_loop, daemon=True).start()
    if OTLP_ENDPOINT:
        threading.Thread(target=send_traces, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
