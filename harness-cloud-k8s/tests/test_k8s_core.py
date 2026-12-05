"""Tests for pure-stdlib _tools/k8s_core and k8s_cli.py."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from k8s_core import (
    TargetFailure,
    audit_k8s_resources,
    diff_k8s_drift,
    inspect_k8s_bundle,
    load_manifests_file,
    render_drift_record_markdown,
    run_k8s_pipeline,
    validate_prometheus_exposition,
)


def test_multidoc_yaml_rbac_and_sandbox_audit() -> None:
    desired = load_manifests_file(HARNESS_ROOT / "fixtures" / "desired.yaml")
    assert len(desired) == 2
    ok_posture = audit_k8s_resources(desired)
    assert ok_posture["facets"]["rbac_audit"]["data"]["finding_count"] == 0
    assert ok_posture["facets"]["sandbox_audit"]["data"]["finding_count"] == 0

    live = load_manifests_file(HARNESS_ROOT / "fixtures" / "live.yaml")
    bad_posture = audit_k8s_resources(live)
    sbx_rules = {f["rule_id"] for f in bad_posture["facets"]["sandbox_audit"]["data"]["findings"]}
    assert {"K8S-SBX-003", "K8S-SBX-004", "K8S-IMG-001", "K8S-RES-001"}.issubset(sbx_rules)

    wild_rbac = audit_k8s_resources([
        {"kind": "ClusterRole", "metadata": {"name": "overbroad"}, "rules": [{"apiGroups": ["*"], "resources": ["*"], "verbs": ["*"]}]},
        {"kind": "ClusterRoleBinding", "metadata": {"name": "admin-bind"}, "roleRef": {"name": "cluster-admin"}, "subjects": [{"kind": "ServiceAccount", "name": "app"}]},
    ])
    rbac_rules = {f["rule_id"] for f in wild_rbac["facets"]["rbac_audit"]["data"]["findings"]}
    assert {"K8S-RBAC-001", "K8S-RBAC-003"}.issubset(rbac_rules)


def test_drift_diff_and_prometheus_validation() -> None:
    des = load_manifests_file(HARNESS_ROOT / "fixtures" / "desired.yaml")
    liv = load_manifests_file(HARNESS_ROOT / "fixtures" / "live.yaml")
    drift = diff_k8s_drift(des, liv)
    d_data = drift["facets"]["manifest_drift"]["data"]
    assert d_data["drifted"] is True
    assert len(d_data["modified"]) == 1

    bad_prom = validate_prometheus_exposition("not a valid metric line\n")
    assert bad_prom["facets"]["prometheus_exposition"]["data"]["valid"] is False


def test_bundle_tamper_export_and_pipeline_cli() -> None:
    report = run_k8s_pipeline(HARNESS_ROOT / "fixtures" / "k8s_manifest.json")
    assert report["case_id"] == "K8S-DEMO-001"
    assert report["desired_resource_count"] == 2
    assert report["drift_summary"]["drifted"] is True
    assert report["prometheus_summary"]["valid"] is True
    assert report["kg_triples"]["schema"] == "k8s_core.kg_triples/1"
    assert report["sarif"]["version"] == "2.1.0"
    assert "K8S-DEMO-001" in render_drift_record_markdown(report)

    info = inspect_k8s_bundle(report["bundle"], verify=True)
    assert info["envelope_count"] == 3

    report["bundle"]["envelopes"][0]["artifact"]["path"] = "tampered"
    with pytest.raises(TargetFailure):
        inspect_k8s_bundle(report["bundle"], verify=True)

    cli = HARNESS_ROOT / ".agents" / "skills" / "kubernetes-drift-guardian" / "scripts" / "k8s_cli.py"
    proc = subprocess.run(
        [sys.executable, str(cli), "run-pipeline", str(HARNESS_ROOT / "fixtures" / "k8s_manifest.json"), "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["case_id"] == "K8S-DEMO-001"
