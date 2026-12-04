"""Turns the Fluent Bit configuration the chart renders into one that runs without a cluster, so its nest filter and Loki output
(the labels) can be tried against a real Loki.

Input on stdin: the rendered ConfigMap, helm template ... --show-only charts/fluent-bit/templates/configmap.yaml.
Output on stdout: the key fluent-bit.conf with
  - the tail input and the kubernetes filter (it needs the API server) removed;
  - two dummy inputs added that emit what the kubernetes filter would have produced, one record with tenantId and one without;
  - the Loki host replaced by the first argument (default loki).
Everything else (nest filter, output, labels, Remove_Keys) stays as rendered. Standard library only.
"""
import json
import re
import sys

host = sys.argv[1] if len(sys.argv) > 1 else "loki"
text = sys.stdin.read()

m = re.search(r"^  fluent-bit\.conf: \|\n((?:    .*\n|\n)+)", text, re.M)
if not m:
    sys.exit("fluent-bit.conf not found in the ConfigMap")
conf = "\n".join(line[4:] for line in m.group(1).split("\n"))

blocks = re.split(r"(?m)^(?=\[(?:SERVICE|INPUT|FILTER|OUTPUT)\])", conf)
kept = []
for block in blocks:
    head = block.split("\n", 1)[0].strip()
    if head == "[INPUT]":
        continue
    if head == "[FILTER]" and re.search(r"(?m)^\s*Name\s+kubernetes\s*$", block):
        continue
    kept.append(block)
conf = "".join(kept)
conf = re.sub(r"(?m)^(\s*Host\s+).*$", lambda mm: mm.group(1) + host, conf)

# the fields the kubernetes filter adds to a record
k8s = {
    "pod_name": "markets-6d9f7c5b8-x2x4q",
    "namespace_name": "prod",
    "pod_id": "11111111-2222-3333-4444-555555555555",
    "labels": {"app.kubernetes.io/name": "markets", "app.kubernetes.io/instance": "markets", "pod-template-hash": "6d9f7c5b8"},
    "host": "aks-nodepool1-00000000-vmss000000",
    "container_name": "markets",
    "docker_id": "abcdef",
    "container_hash": "docker.io/example/markets@sha256:0000",
    "container_image": "docker.io/example/markets:sha-0000",
}
records = [
    ("kube.chain.a", {"level": 30, "msg": "request completed", "service": "markets", "tenantId": "tenant-a", "correlationId": "chain-check-1", "kubernetes": k8s}),
    ("kube.chain.b", {"level": 30, "msg": "listening on 3000", "service": "markets", "correlationId": "chain-check-2", "kubernetes": k8s}),
]
inputs = "".join(
    "[INPUT]\n    Name dummy\n    Tag %s\n    Rate 1\n    Samples 5\n    Dummy %s\n\n" % (tag, json.dumps(rec, separators=(",", ":")))
    for tag, rec in records
)

# [SERVICE] first, then the inputs, then the filters and the output
head, sep, rest = conf.partition("[FILTER]")
sys.stdout.write(head + inputs + sep + rest)
