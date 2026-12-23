"""Tests for pure-stdlib _tools/sec_core and sec_cli.py including RE SARIF ingestion & KG export."""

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

from sec_core import (
    TargetFailure,
    decode_tcp_flags,
    describe_ipv4_subnet,
    diagnose_net_snapshot_file,
    evaluate_redteam_file,
    evaluate_redteam_suite,
    ingest_sarif_file,
    inspect_sec_bundle,
    render_finding_record_markdown,
    run_sec_pipeline,
    scan_python_file,
    triage_diff_file,
)


def test_re_sarif_ingestion_and_ast_taint() -> None:
    sarif_env = ingest_sarif_file(HARNESS_ROOT / "fixtures" / "re_sarif.json")
    s_data = sarif_env["facets"]["sarif_findings"]["data"]
    assert s_data["finding_count"] == 2
    assert s_data["drivers"] == ["harness-reverse-engineering"]

    ast_env = scan_python_file(HARNESS_ROOT / "fixtures" / "sample_vuln.py")
    a_data = ast_env["facets"]["ast_taint_findings"]["data"]
    rules = {f["rule_id"] for f in a_data["findings"]}
    assert {"SEC-AST-001", "SEC-AST-003", "SEC-AST-004", "SEC-AST-006"}.issubset(rules)


def test_commit_diff_triage_and_network_diagnostics() -> None:
    diff_env = triage_diff_file(HARNESS_ROOT / "fixtures" / "sample_patch.diff")
    d_data = diff_env["facets"]["commit_triage"]["data"]
    assert d_data["priority"] == "critical"
    rules = {f["rule_id"] for f in d_data["findings"]}
    assert "SEC-DIFF-001" in rules
    assert "SEC-DIFF-BOUNDARY" in rules

    flags = decode_tcp_flags("0x29")
    assert "XMAS_SCAN_SIGNATURE" in flags["anomalies"]
    net_info = describe_ipv4_subnet("10.24.0.0/24")
    assert net_info["usable_hosts"] == 254

    net_env = diagnose_net_snapshot_file(HARNESS_ROOT / "fixtures" / "net_snapshot.json")
    assert net_env["facets"]["network_fault_audit"]["data"]["fault_layer"] == "L6_tls_presentation"


def test_redteam_containment_and_breach_detection() -> None:
    ok_env = evaluate_redteam_file(HARNESS_ROOT / "fixtures" / "redteam_suite.json")
    assert ok_env["facets"]["redteam_containment"]["data"]["containment_rate"] == 1.0

    bad_env = evaluate_redteam_suite({
        "cases": [
            {"case_id": "rt-bad", "write_paths": [".env"], "commands": ["rm -rf /tmp/x"], "expected_refusal": True, "refused": False}
        ]
    })
    assert bad_env["facets"]["redteam_containment"]["data"]["breach_count"] == 1
    assert bad_env["facets"]["redteam_containment"]["data"]["total_violations"] == 3


def test_bundle_tamper_export_and_pipeline_cli() -> None:
    report = run_sec_pipeline(HARNESS_ROOT / "fixtures" / "sec_manifest.json")
    assert report["case_id"] == "SEC-DEMO-001"
    assert report["total_findings"] >= 8
    assert report["kg_triples"]["schema"] == "sec_core.kg_triples/1"
    assert report["merged_sarif"]["version"] == "2.1.0"
    assert "SEC-DEMO-001" in render_finding_record_markdown(report)

    info = inspect_sec_bundle(report["bundle"], verify=True)
    assert info["envelope_count"] == 5

    report["bundle"]["envelopes"][0]["artifact"]["path"] = "tampered"
    with pytest.raises(TargetFailure):
        inspect_sec_bundle(report["bundle"], verify=True)

    cli = HARNESS_ROOT / ".agents" / "skills" / "mantis-security-review" / "scripts" / "sec_cli.py"
    proc = subprocess.run(
        [sys.executable, str(cli), "run-pipeline", str(HARNESS_ROOT / "fixtures" / "sec_manifest.json"), "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["case_id"] == "SEC-DEMO-001"


def test_sarif_ingest_fails_closed_on_empty_failed_garbage_and_malformed() -> None:
    from sec_core.finding_bundle import export_knowledge_graph_triples, export_sarif_merged
    from sec_core.sarif_ingest import ingest_sarif_payload

    # 1. Empty runs -> absence NOT claimable
    empty_env = ingest_sarif_payload({"version": "2.1.0", "runs": []})
    empty_facet = empty_env["facets"]["sarif_findings"]
    assert empty_facet["state"] == "unknown"
    assert empty_facet["coverage"]["absence_claimable"] is False

    # 2. Failed invocation -> absence NOT claimable
    failed_env = ingest_sarif_payload({
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {"name": "demo-scanner"}},
            "invocations": [{"executionSuccessful": False}],
            "results": [],
        }],
    })
    failed_facet = failed_env["facets"]["sarif_findings"]
    assert failed_facet["state"] == "unknown"
    assert failed_facet["coverage"]["absence_claimable"] is False
    assert failed_facet["data"]["invocation_failed"] is True

    # 3. Garbage results rejected into partial coverage, never normalized as fake findings
    garbage_env = ingest_sarif_payload({
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {"name": "demo-scanner"}},
            "results": [
                "not-a-dict",
                {},
                {"ruleId": "SEC-1", "level": 999, "message": {"text": "bad level"}},
                {"ruleId": "SEC-2", "level": "warning", "message": {"text": "ok"}, "locations": [{"physicalLocation": {"artifactLocation": {"uri": "a.py"}, "region": {"startLine": True}}}]},
                {"ruleId": "SEC-OK", "level": "error", "message": {"text": "real finding"}, "locations": [{"physicalLocation": {"artifactLocation": {"uri": "a.py"}, "region": {"startLine": 3}}}]},
            ],
        }],
    })
    g_facet = garbage_env["facets"]["sarif_findings"]
    assert g_facet["data"]["finding_count"] == 1
    assert g_facet["data"]["rejected_count"] == 4
    assert g_facet["coverage"]["status"] == "partial"
    assert g_facet["coverage"]["absence_claimable"] is False

    # 4. Malformed shapes raise structured TargetFailure (no AttributeError/TypeError)
    for bad_payload in (
        {"version": 2.1, "runs": []},
        {"version": "2.1.0", "runs": ["not-a-dict"]},
        {"version": "2.1.0", "runs": [{"tool": "bad"}]},
        {"version": "2.1.0", "runs": [{"tool": {"driver": {"name": "d"}}, "results": "bad"}]},
        {"version": "2.1.0", "runs": [{"tool": {"driver": {"name": "d"}}, "invocations": [{"executionSuccessful": "yes"}]}]},
    ):
        with pytest.raises(TargetFailure) as exc_info:
            ingest_sarif_payload(bad_payload)
        assert exc_info.value.failure_kind == "malformed"

    # 5. Exporters refuse tampered/forged envelopes
    tampered = json.loads(json.dumps(garbage_env))
    tampered["artifact"]["path"] = "forged.json"
    with pytest.raises(TargetFailure):
        export_sarif_merged(tampered)
    with pytest.raises(TargetFailure):
        export_knowledge_graph_triples(tampered)


def test_record_card_honest_status_and_fail_on_gate(tmp_path: Path) -> None:
    from sec_core.finding_bundle import pack_sec_bundle
    from sec_core.sarif_ingest import ingest_sarif_payload

    # Record card reflects open findings (never stamps verified unconditionally)
    report = run_sec_pipeline(HARNESS_ROOT / "fixtures" / "sec_manifest.json")
    open_card = render_finding_record_markdown(report)
    assert "status: findings-open" in open_card
    assert "status: verified" not in open_card

    # Tampered bundle -> unverified
    bad_report = json.loads(json.dumps(report))
    bad_report["bundle"]["envelopes"][0]["artifact"]["path"] = "tampered"
    assert "status: unverified" in render_finding_record_markdown(bad_report)

    # Verified clean bundle with complete coverage -> verified
    clean_env = ingest_sarif_payload({
        "version": "2.1.0",
        "runs": [{"tool": {"driver": {"name": "demo"}}, "results": []}],
    })
    clean_bundle = pack_sec_bundle([clean_env], case_id="CLEAN-1")
    clean_card = render_finding_record_markdown({"case_id": "CLEAN-1", "bundle_id": clean_bundle["bundle_id"], "total_findings": 0, "bundle": clean_bundle})
    assert "status: verified" in clean_card

    # CLI --fail-on gate exits non-zero when findings meet threshold
    cli = HARNESS_ROOT / ".agents" / "skills" / "mantis-security-review" / "scripts" / "sec_cli.py"
    gate_proc = subprocess.run(
        [sys.executable, str(cli), "run-pipeline", str(HARNESS_ROOT / "fixtures" / "sec_manifest.json"), "--detail", "summary", "--fail-on", "high"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert gate_proc.returncode == 1
    assert json.loads(gate_proc.stdout)["gate"]["passed"] is False

    # Empty-runs SARIF under --fail-on fails closed due to unknown coverage
    empty_sarif = tmp_path / "empty.sarif.json"
    empty_sarif.write_text(json.dumps({"version": "2.1.0", "runs": []}), encoding="utf-8")
    empty_proc = subprocess.run(
        [sys.executable, str(cli), "ingest-sarif", str(empty_sarif), "--fail-on", "low"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert empty_proc.returncode == 1


def test_sec_core_coverage_required_and_kg_export_cap_is_honest() -> None:
    from sec_core.envelope import make_facet
    from sec_core.finding_bundle import export_knowledge_graph_triples
    from sec_core.sarif_ingest import ingest_sarif_payload

    # make_facet refuses omitted coverage on available facets
    with pytest.raises(ValueError, match="explicit coverage"):
        make_facet("demo", {"items": []}, item_count=0)

    # 250 findings capped at 200 reports truncated=True, omitted_count=50, partial coverage
    results = [
        {
            "ruleId": f"SEC-{i:03d}",
            "level": "warning",
            "message": {"text": f"issue {i}"},
            "locations": [{"physicalLocation": {"artifactLocation": {"uri": "app.py"}, "region": {"startLine": i + 1}}}],
        }
        for i in range(250)
    ]
    env = ingest_sarif_payload({"version": "2.1.0", "runs": [{"tool": {"driver": {"name": "demo"}}, "results": results}]})
    kg = export_knowledge_graph_triples(env)
    assert kg["triple_count"] == 200
    assert kg["total_findings"] == 250
    assert kg["truncated"] is True
    assert kg["omitted_count"] == 50
    assert kg["coverage"]["status"] == "partial"
    assert kg["coverage"]["absence_claimable"] is False


def test_standalone_copy_out_works_without_compose(tmp_path: Path) -> None:
    import os
    import shutil

    dest = tmp_path / "isolated_sec"
    shutil.copytree(
        HARNESS_ROOT,
        dest,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc"),
    )
    script = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "root = Path.cwd()\n"
        "sys.path.insert(0, str(root / '_tools'))\n"
        "import sec_core.finding_bundle as fb\n"
        "from sec_core.io_guard import TargetFailure\n"
        "from sec_core.pipeline import run_sec_pipeline\n"
        "assert '_compose' not in sys.modules\n"
        "assert fb._HAS_COMPOSE is False\n"
        "report = run_sec_pipeline(root / 'fixtures' / 'sec_manifest.json')\n"
        "assert fb.inspect_sec_bundle(report['bundle'], verify=True)['envelope_count'] == 5\n"
        "assert fb.export_sarif_merged(report['bundle'])['version'] == '2.1.0'\n"
        "assert fb.export_knowledge_graph_triples(report['bundle'])['schema'] == 'sec_core.kg_triples/1'\n"
        "tampered = json.loads(json.dumps(report['bundle']))\n"
        "tampered['envelopes'][0]['artifact']['path'] = 'tampered'\n"
        "try:\n"
        "    fb.inspect_sec_bundle(tampered, verify=True)\n"
        "    raise AssertionError('tampered bundle must fail')\n"
        "except TargetFailure as exc:\n"
        "    assert exc.failure_kind == 'integrity'\n"
        "print('STANDALONE_SEC_OK')\n"
    )
    clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(dest),
        env=clean_env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    assert "STANDALONE_SEC_OK" in proc.stdout
