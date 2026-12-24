"""Runs access log lines of Traefik through the real Fluent Bit with the filter of the chart, and fails when an invite code,
the id of a payment page or a visitor's address is still in the output.

Usage: python3 scripts/gateway-log-check.py [fluent-bit binary]
Without a binary it runs the image pinned in helm/values.yaml with Docker. Needs helm. Standard library only.
"""
import json
import pathlib
import re
import subprocess
import sys
import tempfile
import textwrap

ROOT = pathlib.Path(__file__).resolve().parent.parent
CODE = "Zk3vQ9xT1mB7rLw2"
UUID = "3f2b8c1e-5d47-4a90-9b1c-7e6f5a4d3c2b"
# requested path -> path that may be stored
PATHS = {
    f"/v1/invites/{CODE}/accept": "/v1/invites/:hidden/accept",
    "/v1/invites/short": "/v1/invites/:hidden",
    "/v1/invites/accept": "/v1/invites/accept",
    f"/v1/invite/{CODE}": "/v1/invite/:hidden",
    f"/checkout/cs_{CODE}": "/checkout/:hidden",
    f"/checkout/cs_{CODE}/pay": "/checkout/:hidden/pay",
    f"/checkout//cs_{CODE}/decline": "/checkout//:hidden/decline",
    f"/v1/checkout-sessions/cs_{CODE}": "/v1/checkout-sessions/:hidden",
    f"/v1/markets?code={CODE}": "/v1/markets",
    f"/v1/markets/{UUID}/orders": f"/v1/markets/{UUID}/orders",
    "/assets/index-B4kd92LmQx1.js": "/assets/index-B4kd92LmQx1.js",
    "/": "/",
}


ADDRESS = "203.0.113.7:4711"
# other lines of Traefik: (record, the same record as it may be stored)
OTHERS = [
    ({"message": f"Recovered from panic in HTTP handler [{ADDRESS} - /checkout/cs_{CODE}]: boom"},
     {"message": "Recovered from panic in HTTP handler [:hidden]: boom"}),
    ({"message": "Error while closing connection", "error": f"close tcp 10.0.0.4:8443->{ADDRESS}: broken pipe"},
     {"message": "Error while closing connection", "error": "close tcp 10.0.0.4:8443->:hidden: broken pipe"}),
    ({"log": f'{{"RequestPath":"/v1/invites/{CODE}/acc'}, {"log": ":hidden"}),
]


def rendered(template):
    command = ["helm", "template", "observability", str(ROOT / "helm"), "--namespace", "monitoring",
               "--show-only", f"charts/fluent-bit/templates/{template}"]
    return subprocess.run(command, check=True, capture_output=True, text=True, encoding="utf-8").stdout


def lua_script():
    # the chart writes the script as one double-quoted YAML string, which is JSON apart from \x escapes it does not use here
    return json.loads(re.search(r'^\s+gateway-log\.lua: (".*")$', rendered("configmap-luascripts.yaml"), re.M).group(1))


def lua_filter():
    config = rendered("configmap.yaml")
    if not 0 < config.find("Name kubernetes") < config.find("Name lua"):
        sys.exit("the lua filter must come after the kubernetes filter, which unpacks the JSON line")
    for block in re.split(r"(?=^    \[)", config, flags=re.M):
        if block.startswith("    [FILTER]") and re.search(r"Name lua$", block, re.M):
            return textwrap.dedent(block)
    sys.exit("the chart renders no lua filter")


def run(folder, inside, command):
    (folder / "gateway-log.lua").write_text(lua_script(), encoding="utf-8", newline="\n")
    (folder / "parsers.conf").write_text("[PARSER]\n    Name json\n    Format json\n", encoding="utf-8")
    lines = [json.dumps({"RequestPath": path, "ClientAddr": ADDRESS, "ClientHost": "203.0.113.7", "ClientPort": "4711",
                         "DownstreamStatus": 200}) for path in PATHS]
    lines += [json.dumps(record) for record, _ in OTHERS]
    (folder / "access.log").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    (folder / "fluent-bit.conf").write_text(f"""[SERVICE]
    Flush 1
    Log_Level error
    Parsers_File {inside}/parsers.conf
[INPUT]
    Name tail
    Tag kube.var.log.containers.traefik-5d9c_gateway_traefik-0123.log
    Path {inside}/access.log
    Parser json
    Read_from_Head on
    Exit_On_Eof on
{lua_filter().replace("/fluent-bit/scripts", inside)}
[OUTPUT]
    Name stdout
    Match *
    Format json_lines
""", encoding="utf-8", newline="\n")
    return subprocess.run([*command, "-c", f"{inside}/fluent-bit.conf"], capture_output=True, text=True, encoding="utf-8", timeout=60)


def main():
    with tempfile.TemporaryDirectory() as name:
        folder = pathlib.Path(name)
        if len(sys.argv) > 1:
            result = run(folder, folder.as_posix(), [sys.argv[1]])
        else:
            values = (ROOT / "helm/values.yaml").read_text(encoding="utf-8")
            tag, digest = re.search(r"^fluent-bit:.*?tag: (\S+)\s+digest: (\S+)", values, re.M | re.S).groups()
            folder.chmod(0o755)
            image = f"cr.fluentbit.io/fluent/fluent-bit:{tag}@{digest}"
            command = ["docker", "run", "--rm", "-v", f"{folder}:/check:ro", image, "/fluent-bit/bin/fluent-bit"]
            result = run(folder, "/check", command)
    records = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
    if len(records) != len(PATHS) + len(OTHERS):
        sys.exit(f"{len(records)} of {len(PATHS) + len(OTHERS)} lines came out\n{result.stdout}\n{result.stderr}")
    failures = 0
    for (path, expected), record in zip(PATHS.items(), records):
        addresses = [key for key in record if key.startswith("Client")]
        good = record["RequestPath"] == expected and not addresses and record["DownstreamStatus"] == 200
        failures += not good
        print("ok  " if good else "FAIL", path, "->", record["RequestPath"], *addresses)
    for (_, expected), record in zip(OTHERS, records[len(PATHS):]):
        stored = {key: value for key, value in record.items() if key != "date"}
        failures += stored != expected
        print("ok  " if stored == expected else "FAIL", stored)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
