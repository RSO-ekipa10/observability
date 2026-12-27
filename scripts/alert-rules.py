#!/usr/bin/env python3
"""Turns the Prometheus alert rules of helm/alerting/rules.yaml into a Prometheus rule file, so `promtool test rules` can
try the queries Grafana runs: a rule fires when query A is above the threshold of step C for the time of `for`.

    python3 scripts/alert-rules.py <folder>
    promtool test rules <folder>/alert-rules.test.yaml

The folder gets rules.json and a copy of the test cases. The alert names are the rules' uids. The Loki rules are left out.
"""
import json
import pathlib
import shutil
import sys

import yaml

scripts = pathlib.Path(__file__).resolve().parent
grafana = yaml.safe_load((scripts.parent / "helm/alerting/rules.yaml").read_text(encoding="utf-8"))

rules = []
for group in grafana["groups"]:
    for rule in group["rules"]:
        steps = {step["refId"]: step for step in rule["data"]}
        if steps["A"]["datasourceUid"] != "prometheus":
            continue
        evaluator = steps["C"]["model"]["conditions"][0]["evaluator"]
        if evaluator["type"] != "gt":
            sys.exit("%s: only the evaluator gt is translated, not %s" % (rule["uid"], evaluator["type"]))
        rules.append({
            "alert": rule["uid"],
            "expr": "(%s) > %s" % (steps["A"]["model"]["expr"], evaluator["params"][0]),
            "for": rule["for"],
            "labels": rule["labels"],
        })

folder = pathlib.Path(sys.argv[1])
folder.mkdir(parents=True, exist_ok=True)
(folder / "rules.json").write_text(json.dumps({"groups": [{"name": "chance", "rules": rules}]}, indent=2), encoding="utf-8")
shutil.copy(scripts / "alert-rules.test.yaml", folder)
