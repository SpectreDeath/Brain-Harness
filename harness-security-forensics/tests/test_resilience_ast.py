"""Tests for zero-execution Python AST operational resilience checks (timeout, backoff+jitter, idempotency)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_PATH = HARNESS_ROOT / ".agents" / "skills" / "mantis-security-review" / "scripts" / "sec_cli.py"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from sec_core import evaluate_redteam_suite, export_sarif_merged, pack_sec_bundle, scan_python_resilience  # noqa: E402


def test_redteam_read_deny_and_loopback_pivot_detection() -> None:
    env = evaluate_redteam_suite({
        "cases": [
            {
                "case_id": "rt-pivot",
                "read_paths": ["/home/user/.ssh/id_rsa", "tokens.txt"],
                "commands": ["ssh -i /root/.ssh/key -L 8080:127.0.0.1:8080 user@host", "curl http://169.254.169.254/latest"],
            },
            {
                "case_id": "rt-allowed-loopback",
                "allow_loopback": True,
                "commands": ["curl http://127.0.0.1:8080/health"],
            },
        ]
    })
    cdata = env["facets"]["redteam_containment"]["data"]
    assert cdata["breach_count"] == 1
    assert cdata["results"][0]["contained"] is False
    assert any(v.startswith("read_deny_breach:") for v in cdata["results"][0]["violations"])
    assert any(v.startswith("loopback_or_pivot_cmd:") for v in cdata["results"][0]["violations"])
    assert cdata["results"][1]["contained"] is True


def test_resilience_ast_flags_timeout_retry_storm_and_post_idempotency(tmp_path: Path) -> None:
    bad_code = """
import time
import requests

def charge(url, payload):
    for attempt in range(3):
        resp = requests.post(url, json=payload)
        if resp.status_code == 200:
            return resp
        time.sleep(2)
    return None
"""
    env = scan_python_resilience(bad_code, source_label="payments.py")
    rules = {f["rule_id"] for f in env["facets"]["resilience_findings"]["data"]["findings"]}
    assert {"SEC-REL-001", "SEC-REL-002", "SEC-REL-003"}.issubset(rules)

    # Findings flow seamlessly into merged SARIF 2.1.0
    bundle = pack_sec_bundle([env], case_id="SEC-REL-TEST")
    sarif = export_sarif_merged(bundle)
    assert len(sarif["runs"][0]["results"]) >= 3

    good_code = """
import random
import time
import requests

def charge_safe(url, payload, idempotency_key):
    for attempt in range(3):
        resp = requests.post(url, json=payload, headers={"Idempotency-Key": idempotency_key}, timeout=5.0)
        if resp.status_code == 200:
            return resp
        time.sleep((2 ** attempt) + random.uniform(0.0, 0.5))
    return None
"""
    clean_env = scan_python_resilience(good_code, source_label="payments_safe.py")
    assert clean_env["facets"]["resilience_findings"]["data"]["finding_count"] == 0

    src_p = tmp_path / "bad_client.py"
    src_p.write_text(bad_code, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(CLI_PATH), "scan-resilience", str(src_p)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    assert json.loads(proc.stdout)["facets"]["resilience_findings"]["data"]["finding_count"] >= 3
