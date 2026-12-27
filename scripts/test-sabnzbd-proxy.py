#!/usr/bin/env python3
"""Keep SABnzbd forwarding trust separate from client networks."""

import os
import subprocess
import tempfile
from ipaddress import IPv4Address
from pathlib import Path

import yaml

root = Path(__file__).resolve().parents[1]
release = yaml.safe_load((root / "kubernetes/apps/media/sabnzbd/app/helmrelease.yaml").read_text())
app = release["spec"]["values"]["controllers"]["sabnzbd"]["containers"]["app"]
env = app["env"]
assert env.get("SABNZBD__VERIFY_XFF_HEADER") == "1", "Forwarded requests will be rejected"
assert env["SAB_NODE_IP"]["valueFrom"]["fieldRef"]["fieldPath"] == "status.hostIP"
trusted = env["SABNZBD__XFF_TRUSTED_HOSTS"]
assert trusted["dependsOn"] == "SAB_NODE_IP", "Expand the node address before the trust list"
value = trusted["value"]
lookup = 'lookup "cilium.io/v2" "CiliumNode" "" ""'
assert value.count(lookup) == 1

# Exercise the actual Helm expression offline, replacing only the API read.
with tempfile.TemporaryDirectory() as directory:
    chart = Path(directory)
    (chart / "Chart.yaml").write_text("apiVersion: v2\nname: peers\nversion: 0.1.0\n")
    (chart / "templates").mkdir()
    (chart / "templates/peers.yaml").write_text(
        'apiVersion: v1\nkind: ConfigMap\nmetadata: {name: peers}\ndata:\n  peers: "'
        + value.replace(lookup, ".Values.nodes") + '"\n'
    )

    def render(items):
        output = subprocess.check_output(
            [os.environ.get("HELM_BIN", "helm"), "template", "peers", directory, "-f", "-"],
            input=yaml.safe_dump({"nodes": {"items": items}}), text=True, timeout=30,
        )
        return yaml.safe_load(output)["data"]["peers"].split(",")

    def node(address, **metadata):
        return {"metadata": metadata, "spec": {"ingress": {"ipv4": address}}}

    first, second, stale = (str(IPv4Address(i)) for i in range(1, 4))
    assert render([]) == ["$(SAB_NODE_IP)"], "Empty trust falls back to all private networks"
    assert render([
        node(second), node(first), node(second), node(stale, deletionTimestamp="deleting"),
        node("*"), node(first + "/8"), node(""), {"metadata": {}, "spec": {}},
    ]) == ["$(SAB_NODE_IP)", first, second]

assert "SABNZBD__LOCAL_RANGES_ENTRIES" not in env
assert "SABNZBD__HOST_WHITELIST_ENTRIES" in env
print("PASS: SABnzbd verifies forwarding from explicit proxy peers")
