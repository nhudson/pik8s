#!/usr/bin/env python3
"""Contract tests for Tailscale API, subnet, and media access."""

from __future__ import annotations

import ipaddress
import runpy
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "kubernetes/apps/network/tailscale/app"
RBAC = ROOT / "kubernetes/apps/security/hermes-reader/clusterrolebinding.json"
ROUTE_VARIABLE = "${SECRET_INFRASTRUCTURE_CIDR}"


def load_yaml(name: str) -> dict:
    with (APP / name).open(encoding="utf-8") as stream:
        return yaml.safe_load(stream)


def check_media_ingress(app: str) -> None:
    app_dir = ROOT / "kubernetes/apps/media" / app / "app"
    rendered = subprocess.check_output(
        ["kustomize", "build", str(app_dir), "--load-restrictor=LoadRestrictionsNone"],
        text=True,
    )
    ingresses = [doc for doc in yaml.safe_load_all(rendered) if doc and doc["kind"] == "Ingress"]
    assert len(ingresses) == 1, f"{app} must render one Tailscale Ingress"
    ingress = ingresses[0]
    assert ingress["apiVersion"] == "networking.k8s.io/v1"
    metadata = ingress["metadata"]
    assert (metadata["name"], metadata["namespace"]) == (app, "media")
    # Dedicated policy scope; don't inherit the shared proxy tag or enable Funnel.
    assert metadata["annotations"] == {"tailscale.com/tags": "tag:k8s-media"}
    spec = ingress["spec"]
    assert spec["ingressClassName"] == "tailscale"
    assert spec["tls"] == [{"hosts": [app]}]
    expected_path = {
        "path": "/",
        "pathType": "Prefix",
        "backend": {"service": {"name": app, "port": {"name": "http"}}},
    }
    assert spec["rules"] == [{"http": {"paths": [expected_path]}}]


def main() -> None:
    for app in ("sonarr", "radarr"):
        check_media_ingress(app)

    release = load_yaml("helmrelease.yaml")
    proxy_config = release["spec"]["values"]["apiServerProxyConfig"]
    # Impersonation RBAC is required by the dedicated ProxyGroup. Keeping the
    # in-process proxy disabled prevents the operator device becoming an API endpoint.
    assert proxy_config == {"allowImpersonation": "true", "mode": "false"}

    api_proxy = load_yaml("api-proxy.yaml")
    assert api_proxy["apiVersion"] == "tailscale.com/v1alpha1"
    assert api_proxy["kind"] == "ProxyGroup"
    assert api_proxy["spec"] == {
        "type": "kube-apiserver",
        "replicas": 2,
        "tags": ["tag:k8s-api"],
        "kubeAPIServer": {"mode": "auth"},
    }

    proxy_class = load_yaml("connector-proxyclass.yaml")
    pod = proxy_class["spec"]["statefulSet"]["pod"]
    expected_labels = {"app.kubernetes.io/part-of": "tailscale-infrastructure-connector"}
    assert pod["labels"] == expected_labels
    required = pod["affinity"]["podAntiAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"]
    assert required == [
        {
            "labelSelector": {"matchLabels": expected_labels},
            "topologyKey": "kubernetes.io/hostname",
        }
    ]

    connector = load_yaml("connector.yaml")
    assert connector["apiVersion"] == "tailscale.com/v1alpha1"
    assert connector["kind"] == "Connector"
    assert connector["spec"] == {
        "replicas": 2,
        "hostnamePrefix": "infrastructure-subnet-",
        "proxyClass": "tailscale-connector-ha",
        "tags": ["tag:k8s-subnet"],
        "subnetRouter": {"advertiseRoutes": [ROUTE_VARIABLE]},
    }

    # The route remains a Flux substitution token in the public manifest.
    public_route = connector["spec"]["subnetRouter"]["advertiseRoutes"][0]
    try:
        ipaddress.ip_network(public_route)
    except ValueError:
        pass
    else:
        raise AssertionError("public Connector manifest contains a literal route")

    binding = yaml.safe_load(RBAC.read_text(encoding="utf-8"))
    assert binding["subjects"] == [
        {
            "apiGroup": "rbac.authorization.k8s.io",
            "kind": "Group",
            "name": "hermes-readers",
        }
    ]

    kustomization = load_yaml("kustomization.yaml")
    assert set(kustomization["resources"]) == {
        "./api-proxy.yaml",
        "./connector-proxyclass.yaml",
        "./connector.yaml",
        "./helmrelease.yaml",
    }

    assert not (ROOT / "kubernetes/flux/vars/tailscale-settings.sops.yaml").exists()
    contracts = runpy.run_path(str(ROOT / "scripts/bootstrap-secrets.py"))["CONTRACTS"]
    route_contract = next(contract for contract in contracts if contract["secret"] == "tailscale-settings")
    assert route_contract["namespace"] == "flux-system"
    assert route_contract["item"] == "tailscale-settings"
    assert route_contract["keys"] == ("SECRET_INFRASTRUCTURE_CIDR",)

    flux_apps = yaml.safe_load((ROOT / "kubernetes/flux/apps.yaml").read_text(encoding="utf-8"))
    top_level_sources = flux_apps["spec"]["postBuild"]["substituteFrom"]
    assert {source["name"] for source in top_level_sources} >= {"tailscale-settings"}
    nested_patch = yaml.safe_load(flux_apps["spec"]["patches"][0]["patch"])
    nested_sources = nested_patch["spec"]["postBuild"]["substituteFrom"]
    assert {source["name"] for source in nested_sources} >= {"tailscale-settings"}

    print("PASS: Tailscale API proxy, impersonation, subnet HA, and media ingress contracts")


if __name__ == "__main__":
    main()
