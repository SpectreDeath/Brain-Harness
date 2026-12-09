"""Tests for Kubernetes workload resilience & SRE Four Golden Signals / P99 audits."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_PATH = HARNESS_ROOT / ".agents" / "skills" / "kubernetes-drift-guardian" / "scripts" / "k8s_cli.py"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from k8s_core import audit_k8s_resilience, check_prometheus_golden_signals, export_sarif_findings, pack_k8s_bundle  # noqa: E402


def test_k8s_resilience_probes_replicas_ingress_and_sarif() -> None:
    resources = [
        {
            "kind": "Deployment",
            "metadata": {"name": "lunch-api", "namespace": "prod"},
            "spec": {"replicas": 1, "template": {"spec": {"containers": [{"name": "api"}]}}},
        },
        {
            "kind": "Ingress",
            "metadata": {"name": "lunch-edge", "namespace": "prod", "annotations": {}},
        },
    ]
    env = audit_k8s_resilience(resources, source_label="lunch.yaml")
    data = env["facets"]["resilience_audit"]["data"]
    rules = {f["rule_id"] for f in data["findings"]}
    assert {"K8S-REL-001", "K8S-REL-002", "K8S-REL-003", "K8S-REL-004", "K8S-REL-005"}.issubset(rules)

    bundle = pack_k8s_bundle([env], case_id="K8S-REL-TEST")
    sarif = export_sarif_findings(bundle)
    assert len(sarif["runs"][0]["results"]) == 5

    healthy = audit_k8s_resilience([
        {
            "kind": "Deployment",
            "metadata": {"name": "lunch-api", "namespace": "prod"},
            "spec": {
                "replicas": 3,
                "template": {
                    "spec": {
                        "containers": [{"name": "api", "readinessProbe": {"httpGet": {"path": "/healthz"}}, "livenessProbe": {"httpGet": {"path": "/livez"}}}]
                    }
                },
            },
        },
        {
            "kind": "Ingress",
            "metadata": {"name": "lunch-edge", "namespace": "prod", "annotations": {"nginx.ingress.kubernetes.io/limit-rps": "20", "nginx.ingress.kubernetes.io/proxy-read-timeout": "10"}},
        },
    ])
    assert healthy["facets"]["resilience_audit"]["data"]["finding_count"] == 0


def test_prometheus_golden_signals_and_cli(tmp_path: Path) -> None:
    full_prom = "\n".join([
        "# TYPE http_request_duration_seconds histogram",
        'http_request_duration_seconds_bucket{le="0.2"} 95',
        "http_requests_total 100",
        "http_errors_total 2",
        "worker_slots_in_flight 4",
    ])
    good = check_prometheus_golden_signals(full_prom)
    gdata = good["facets"]["golden_signals"]["data"]
    assert gdata["missing_signals"] == []
    assert gdata["p99_histogram_ready"] is True
    assert gdata["finding_count"] == 0

    sparse_prom = "# TYPE http_requests_total counter\nhttp_requests_total 50\n"
    prom_file = tmp_path / "sparse.prom"
    prom_file.write_text(sparse_prom, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(CLI_PATH), "check-golden-signals", str(prom_file)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    out = json.loads(proc.stdout)
    pdata = out["facets"]["golden_signals"]["data"]
    assert set(pdata["missing_signals"]) == {"latency", "errors", "saturation"}
    assert pdata["p99_histogram_ready"] is False
