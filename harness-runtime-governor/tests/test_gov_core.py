"""Tests for pure-stdlib _tools/gov_core and gov_cli.py."""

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

from gov_core import (
    TargetFailure,
    audit_and_repair_session_tree,
    audit_session_jsonl_file,
    evaluate_4tier_permissions,
    evaluate_elephant_goldfish_review,
    evaluate_separation_of_duties,
    inspect_gov_bundle,
    resolve_4layer_skill_precedence,
    run_gov_pipeline,
)


def test_session_dag_branch_and_tool_repair() -> None:
    env = audit_session_jsonl_file(HARNESS_ROOT / "fixtures" / "session_tree.jsonl")
    d = env["facets"]["session_dag"]["data"]
    assert d["valid_dag"] is True
    assert d["branch_points"] == ["ev-001"]
    assert d["unpaired_tool_calls"] == ["tc-2"]
    assert d["repaired_event_count"] == 5

    cyc = audit_and_repair_session_tree([{"id": "a", "parent_id": "b"}, {"id": "b", "parent_id": "a"}])
    assert cyc["facets"]["session_dag"]["data"]["valid_dag"] is False


def test_4tier_permissions_and_skill_precedence() -> None:
    res = evaluate_4tier_permissions([
        {"tool": "read", "tier": "READ_ONLY", "path": "/workspace/a.py"},
        {"tool": "write", "tier": "WORKSPACE_WRITE", "path": "/workspace/../etc/passwd"},
    ])
    d = res["facets"]["permission_sandbox"]["data"]
    assert d["allowed_count"] == 1
    assert d["denied_count"] == 1

    resolved = resolve_4layer_skill_precedence([
        {"name": "s1", "layer": "builtin", "version": "1.0"},
        {"name": "s1", "layer": "override", "version": "9.0"},
    ])
    assert resolved["s1"]["layer"] == "override"


def test_antagonistic_review_bundle_and_cli() -> None:
    blocked = evaluate_elephant_goldfish_review({"stages": {"S1_spec_check": {"elephant_pass": True, "goldfish_pass": False}}})
    assert blocked["facets"]["antagonistic_review"]["data"]["verdict"] == "BLOCKED"

    report = run_gov_pipeline(HARNESS_ROOT / "fixtures" / "gov_manifest.json")
    assert report["case_id"] == "GOV-DEMO-001"
    assert report["review_summary"]["verdict"] == "APPROVED"
    assert report["context_stack_summary"]["valid"] is True
    assert report["sandbox_summary"]["denied_count"] == 2
    assert report["kg_triples"]["schema"] == "gov_core.kg_triples/1"

    info = inspect_gov_bundle(report["bundle"], verify=True)
    assert info["envelope_count"] == 3

    report["bundle"]["envelopes"][0]["artifact"]["path"] = "tampered"
    with pytest.raises(TargetFailure):
        inspect_gov_bundle(report["bundle"], verify=True)

    cli = HARNESS_ROOT / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
    proc = subprocess.run(
        [sys.executable, str(cli), "run-pipeline", str(HARNESS_ROOT / "fixtures" / "gov_manifest.json"), "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["case_id"] == "GOV-DEMO-001"


def test_separation_of_duties_objections_and_append_only(tmp_path: Path) -> None:
    parts = {
        "alice": {"kind": "human"},
        "bob": {"kind": "human"},
        "carol": {"kind": "human"},
        "agent": {"kind": "model"},
    }
    grants = [
        {"participant": "bob", "permission": "authorize_consequential", "status": "active"},
        {"participant": "carol", "permission": "resolve_objections", "status": "active"},
    ]
    bad = evaluate_separation_of_duties(
        {
            "risk_class": "consequential",
            "requested_by": "alice",
            "authorized_by": "alice",
            "status": "granted",
            "risk_reviews": [{"reviewer": "alice", "recommendation": "proceed"}],
        },
        objections=[
            {
                "id": "OBJ-0001",
                "status": "resolved-rejected",
                "raised_by": "agent",
                "parties_objected_to": ["bob"],
                "resolution": {"resolved_by": "bob", "dissent": ""},
            }
        ],
        append_only_diff=[{"status": "D", "path": "objections/OBJ-0001.yaml"}],
        participants=parts,
        authority_grants=grants,
    )
    bdata = bad["facets"]["governance_separation"]["data"]
    assert bdata["compliant"] is False
    codes = {v["code"] for v in bdata["violations"]}
    assert {"AUTHZ", "RISK", "OBJ", "APPEND"} <= codes

    good_spec = {
        "action_spec": {
            "risk_class": "consequential",
            "requested_by": "alice",
            "authorized_by": "bob",
            "status": "granted",
            "risk_reviews": [{"reviewer": "carol", "recommendation": "proceed"}],
        },
        "objections": [
            {
                "id": "OBJ-0001",
                "status": "resolved-rejected",
                "raised_by": "agent",
                "parties_objected_to": ["alice"],
                "resolution": {"resolved_by": "carol", "dissent": "Agent objection preserved for external review."},
            }
        ],
        "append_only_diff": [{"status": "A", "path": "decisions/ADR-0001.yaml"}],
        "participants": parts,
        "authority_grants": grants,
    }
    good = evaluate_separation_of_duties(
        good_spec["action_spec"],
        objections=good_spec["objections"],
        append_only_diff=good_spec["append_only_diff"],
        participants=parts,
        authority_grants=grants,
    )
    assert good["facets"]["governance_separation"]["data"]["compliant"] is True

    spec_p = tmp_path / "sep.json"
    spec_p.write_text(json.dumps(good_spec), encoding="utf-8")
    cli = HARNESS_ROOT / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
    proc = subprocess.run([sys.executable, str(cli), "audit-separation", str(spec_p)], cwd=str(HARNESS_ROOT), capture_output=True, text=True, check=True)
    assert json.loads(proc.stdout)["facets"]["governance_separation"]["data"]["verdict"] == "APPROVED"
