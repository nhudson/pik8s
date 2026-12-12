#!/usr/bin/env python3
"""Protect private DNS service identity and the DNS chart migration."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]

for prefix, suffix in (("", ""), ("bootstrap/templates/", ".j2")):
    def load(path):
        return yaml.safe_load((ROOT / (prefix + path + suffix)).read_text())

    app = load("kubernetes/apps/network/k8s-gateway/app/helmrelease.yaml")
    spec = app["spec"]
    assert spec.get("chartRef") == {
        "kind": "OCIRepository", "name": "k8s-gateway-oci", "namespace": "flux-system",
    }, "private DNS must use the maintained OCI chart"
    assert "chart" not in spec
    source = load("kubernetes/flux/repositories/oci/k8s-gateway.yaml")
    assert (source["kind"], source["metadata"]["name"]) == ("OCIRepository", "k8s-gateway-oci")
    legacy = load("kubernetes/flux/repositories/helm/k8s-gateway.yaml")
    assert legacy["metadata"]["name"] != source["metadata"]["name"], "flux-local source names must be unique across kinds"
    assert source["spec"]["url"] == "oci://codeberg.org/k8s-gateway/charts/k8s-gateway"
    assert source["spec"]["ref"].get("tag", "").startswith("4.")
    sources = load("kubernetes/flux/repositories/oci/kustomization.yaml")
    assert "./k8s-gateway.yaml" in sources["resources"]

    values = spec["values"]
    assert values["fullnameOverride"] == "k8s-gateway"
    assert values["serviceType"] == "LoadBalancer"
    assert values["deployment"]["dnsPolicy"] == "ClusterFirst"
    assert values["securityContext"]["runAsUser"] == 1000
    assert values["securityContext"]["runAsNonRoot"] is True
    assert values["rollingUpdate"] == {"maxUnavailable": 0, "maxSurge": 1}
    assert values["service"]["externalTrafficPolicy"] == "Cluster"
    annotations = values["service"]["annotations"]
    assert "io.cilium/lb-ipam-ips" in annotations
    assert annotations["prometheus.io/port"] == "9153"
    assert annotations["prometheus.io/scrape"] == "true"
    server, = values["servers"]
    assert (server["port"], server["servicePort"]) == (1053, 53)
    assert all(not zone.get("use_tcp", False) for zone in server["zones"])
    plugins = {p["name"]: p for p in server["plugins"]}
    assert plugins["k8s_gateway"]["parameters"] == "${SECRET_DOMAIN}"
    assert "resources HTTPRoute Service" in plugins["k8s_gateway"]["configBlock"].splitlines()
    assert plugins["forward"]["parameters"] == ". /etc/resolv.conf"

print("PASS: private DNS chart source, service identity, and resolver contract")
