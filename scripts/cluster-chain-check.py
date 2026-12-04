"""Adapts the Fluent Bit configuration of the chart so it can run without a cluster, to check the nest filter and the Loki
output (the labels) against a real Loki.

stdin:  the rendered ConfigMap (helm template ... --show-only charts/fluent-bit/templates/configmap.yaml)
stdout: its fluent-bit.conf, changed like this
  - the tail input and the kubernetes filter (which needs the API server) are dropped;
  - two dummy inputs stand in for the kubernetes filter's output, one record with a tenantId and one without;
  - the Loki host is the first argument (default: loki).
Everything else (nest filter, output, labels, Remove_Keys) is left as rendered. Standard library only.

Usage: helm template ... --show-only charts/fluent-bit/templates/configmap.yaml | python3 scripts/cluster-chain-check.py [loki-host]
"""
import json
import re
import sys

SECTION = re.compile(r"^\[(SERVICE|INPUT|FILTER|OUTPUT)\]")
INDENT = "    "

# what the kubernetes filter would add to every record
POD_METADATA = {
    "pod_name": "markets-6d9f7c5b8-x2x4q",
    "namespace_name": "prod",
    "pod_id": "11111111-2222-3333-4444-555555555555",
    "labels": {
        "app.kubernetes.io/name": "markets",
        "app.kubernetes.io/instance": "markets",
        "pod-template-hash": "6d9f7c5b8",
    },
    "host": "aks-nodepool1-00000000-vmss000000",
    "container_name": "markets",
    "docker_id": "abcdef",
    "container_hash": "docker.io/example/markets@sha256:0000",
    "container_image": "docker.io/example/markets:sha-0000",
}


def fluent_bit_conf(configmap):
    """The lines of the data key fluent-bit.conf, de-indented."""
    lines = configmap.splitlines()
    try:
        start = lines.index("  fluent-bit.conf: |") + 1
    except ValueError:
        sys.exit("fluent-bit.conf not found in the ConfigMap")
    body = []
    for line in lines[start:]:
        if line.strip() and not line.startswith(INDENT):
            break
        body.append(line[len(INDENT):])
    return body


def sections(lines):
    """Groups the lines under their [SECTION] header; text before the first header gets a section of its own."""
    groups = [[]]
    for line in lines:
        if SECTION.match(line):
            groups.append([])
        groups[-1].append(line)
    return [g for g in groups if g]


def is_dropped(section):
    kind = section[0]
    if kind.startswith("[INPUT]"):
        return True
    return kind.startswith("[FILTER]") and any(re.fullmatch(r"\s*Name\s+kubernetes\s*", l) for l in section)


def dummy_input(tag, **fields):
    record = {"level": 30, **fields, "kubernetes": POD_METADATA}
    return [
        "[INPUT]",
        INDENT + "Name dummy",
        INDENT + "Tag " + tag,
        INDENT + "Rate 1",
        INDENT + "Samples 5",
        INDENT + "Dummy " + json.dumps(record, separators=(",", ":")),
        "",
    ]


def main():
    loki_host = sys.argv[1] if len(sys.argv) > 1 else "loki"
    kept = [s for s in sections(fluent_bit_conf(sys.stdin.read())) if not is_dropped(s)]

    stand_ins = dummy_input("kube.chain.a", msg="request completed", service="markets",
                            tenantId="tenant-a", correlationId="chain-check-1")
    stand_ins += dummy_input("kube.chain.b", msg="listening on 3000", service="markets",
                             correlationId="chain-check-2")

    # the inputs go after [SERVICE] and in front of the first filter
    first_filter = next((i for i, s in enumerate(kept) if s[0].startswith("[FILTER]")), len(kept))
    kept.insert(first_filter, stand_ins)

    for section in kept:
        for line in section:
            print(re.sub(r"^(\s*Host\s+).*$", lambda m: m.group(1) + loki_host, line))


main()
