#!/usr/bin/env python3
"""Keep the Flux source and its consumer on the standard Gateway API channel."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]

for prefix, suffix in (("", ""), ("bootstrap/templates/", ".j2")):
    root = ROOT / prefix / "kubernetes"
    source = yaml.safe_load((root / f"flux/repositories/git/gateway-api.yaml{suffix}").read_text())
    ks = yaml.safe_load((root / f"apps/kube-system/gateway-api/ks.yaml{suffix}").read_text())
    spec = ks["spec"]
    assert spec["sourceRef"] == {"kind": source["kind"], "name": source["metadata"]["name"]}
    # Upstream lists standard resources in the parent directory's kustomization.
    assert spec["path"] == "./config/crd", f"{prefix}Gateway API must use the standard entry point"
    assert source["spec"]["ignore"].splitlines() == [
        "/*", "!/config/crd/kustomization.yaml", "!/config/crd/standard",
    ], f"{prefix}Gateway API artifact must include only the standard bundle and entry point"
    assert spec["prune"] is False, "Switching channels must not delete CRDs"

print("PASS: standard Gateway API source, reconciliation path and CRD retention")
