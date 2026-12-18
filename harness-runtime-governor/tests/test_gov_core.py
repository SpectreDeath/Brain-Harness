"""Tests for pure-stdlib _tools/gov_core and gov_cli.py."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
SCRIPTS_DIR = HARNESS_ROOT / ".agents" / "skills" / "shim-harness-governor" / "scripts"
for _p in (TOOLS_DIR, SCRIPTS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from gov_core import (
    SnapshotConflict,
    TargetFailure,
    audit_and_repair_session_tree,
    audit_hook_config,
    audit_session_jsonl_file,
    evaluate_4tier_permissions,
    evaluate_elephant_goldfish_review,
    evaluate_repo_trust_gate,
    evaluate_separation_of_duties,
    inspect_gov_bundle,
    resolve_4layer_skill_precedence,
    run_gov_pipeline,
)
from gov_runtime import PrivateGitSnapshots, execute_lifecycle_hooks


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
        {"tool": "read_root", "tier": "READ_ONLY", "path": "/workspace"},
        {"tool": "write", "tier": "WORKSPACE_WRITE", "path": "/workspace/../etc/passwd"},
        {"tool": "evil_prefix", "tier": "READ_ONLY", "path": "/workspace_evil/secret"},
    ])
    d = res["facets"]["permission_sandbox"]["data"]
    assert d["allowed_count"] == 2
    assert d["denied_count"] == 2
    assert "outside_workspace_jail" in d["decisions"][3]["reasons"]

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


def test_hooks_repo_trust_and_private_git_snapshots(tmp_path: Path) -> None:
    # 1. Repo-origin hooks rejected; user hooks with blocking exit refused; repo trust gate
    bad_hooks = audit_hook_config({"pre_bash": ["echo hi"]}, source_origin="repo")["facets"]["lifecycle_hooks_audit"]["data"]
    assert bad_hooks["valid"] is False

    refused_repo = execute_lifecycle_hooks("pre_bash", {"cmd": "ls"}, {"origin": "repo", "pre_bash": ["exit 0"]}, blocking=True)
    assert refused_repo["allowed"] is False

    blocked_user = execute_lifecycle_hooks(
        "pre_bash",
        {"cmd": "rm -rf"},
        {"origin": "user_config", "pre_bash": [f'{sys.executable} -c "import sys; sys.stderr.write(\'blocked_pre_bash\'); sys.exit(1)"']},
        blocking=True,
    )
    assert blocked_user["allowed"] is False
    assert "blocked_pre_bash" in str(blocked_user["reason"])

    ws_untrusted = tmp_path / "untrusted_ws"
    ws_untrusted.mkdir()
    tr_no = evaluate_repo_trust_gate(ws_untrusted, trusted_workspaces=[])["facets"]["repo_trust_gate"]["data"]
    assert tr_no["trusted"] is False
    assert "AGENTS.md" in tr_no["denied_assets"]
    assert "hooks" in tr_no["denied_assets"]

    tr_yes = evaluate_repo_trust_gate(ws_untrusted, trusted_workspaces=[ws_untrusted])["facets"]["repo_trust_gate"]["data"]
    assert tr_yes["trusted"] is True
    assert "AGENTS.md" in tr_yes["allowed_assets"] and "skills" in tr_yes["allowed_assets"]
    assert tr_yes["decisions"]["hooks"]["reason"] == "user_config_only"
    assert tr_yes["decisions"]["mcp_servers"]["reason"] == "user_config_only"

    # 2. Private git alternates snapshots (writes zero bytes to project .git)
    if shutil.which("git") is None:
        return
    proj = tmp_path / "proj"
    proj.mkdir()
    subprocess.run(["git", "init"], cwd=str(proj), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=str(proj), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "t@e"], cwd=str(proj), capture_output=True, check=True)
    app_py = proj / "app.py"
    app_py.write_text("v1\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=str(proj), capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(proj), capture_output=True, check=True)
    proj_head_before = (proj / ".git" / "HEAD").read_text(encoding="utf-8")

    snap = PrivateGitSnapshots(proj, store_root=tmp_path / "snap_store")
    c_before = snap.checkpoint("before")
    assert (snap.git_dir / "objects" / "info" / "alternates").is_file()
    app_py.write_text("v2_agent\n", encoding="utf-8")
    c_after = snap.checkpoint("after")

    # Concurrent human edit after agent turn triggers SnapshotConflict unless force=True
    app_py.write_text("v3_human\n", encoding="utf-8")
    with pytest.raises(SnapshotConflict):
        snap.restore(c_before["commit"], after_sha=c_after["commit"], force=False)

    restored = snap.restore(c_before["commit"], after_sha=c_after["commit"], force=True)
    assert restored["restored"] is True
    assert app_py.read_text(encoding="utf-8") == "v1\n"
    assert (proj / ".git" / "HEAD").read_text(encoding="utf-8") == proj_head_before
