"""Tests for pure-stdlib gov_core.patchbay session graph, repeated-work & replay/scrub export."""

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
    PATCHBAY_GRAPH_SCHEMA,
    PATCHBAY_REPLAY_SCHEMA,
    TargetFailure,
    build_patchbay_replay_export,
    build_patchbay_session_graph,
    canonical_json,
    export_knowledge_graph_triples,
    inspect_gov_bundle,
    pack_gov_bundle,
    patchbay_replay_digest,
    sha256_hex,
)


def _sealed_compose_receipt(steps: list[dict], *, recipe_id: str = "generic-recipe") -> dict:
    core = {
        "schema": "compose_core.receipt/1",
        "recipe_id": recipe_id,
        "step_count": len(steps),
        "steps": steps,
    }
    return {**core, "receipt_id": "compb:" + sha256_hex(canonical_json(core))}


def _sample_spec() -> tuple[dict, str]:
    rec = _sealed_compose_receipt([
        {"step_id": "step-ingest", "harness": "agent-alpha", "args": ["ingest"]},
        {"step_id": "step-analyze", "harness": "agent-beta", "args": ["analyze"]},
    ])
    rid = rec["receipt_id"]
    spec = {
        "session_id": "session-alpha-01",
        "label": "Generic multi-agent run",
        "receipts": [rec],
        "nodes": [
            {"id": "agent-alpha", "type": "agent", "label": "Coordinator", "role": "coordinator"},
            {"id": "agent-beta", "type": "agent", "label": "Worker", "role": "worker"},
            {
                "id": "step-ingest",
                "type": "step",
                "label": "Ingest inputs",
                "step_key": "ingest",
                "inputs": {"source": "batch-1"},
                "duration_ms": 120.5,
                "receipt_id": rid,
            },
            {
                "id": "step-analyze-1",
                "type": "step",
                "label": "Analyze batch",
                "step_key": "analyze",
                "inputs": {"batch": "batch-1", "mode": "strict"},
                "duration_ms": 200.0,
                "receipt_id": rid,
            },
            {
                "id": "step-analyze-2",
                "type": "step",
                "label": "Analyze batch retry",
                "step_key": "analyze",
                "inputs": {"mode": "strict", "batch": "batch-1"},  # same canonical inputs
                "duration_ms": 180.0,
                "receipt_id": rid,
            },
            {
                "id": "step-analyze-distinct",
                "type": "step",
                "label": "Analyze batch 2",
                "step_key": "analyze",
                "inputs": {"batch": "batch-2", "mode": "strict"},
                "duration_ms": 150.0,
                "receipt_id": rid,
            },
            {"id": "approval-gate-1", "type": "approval", "label": "Operator review", "status": "pending"},
        ],
        "edges": [
            {"id": "e1", "source": "agent-alpha", "target": "agent-beta", "type": "delegation", "label": "delegate"},
            {"id": "e2", "source": "agent-alpha", "target": "step-ingest", "type": "command", "label": "run ingest"},
            {"id": "e3", "source": "step-ingest", "target": "step-analyze-1", "type": "command", "label": "pipe"},
            {"id": "e4", "source": "agent-beta", "target": "step-analyze-1", "type": "delegation", "label": "assign"},
            {"id": "e5", "source": "step-analyze-1", "target": "step-analyze-2", "type": "command", "label": "rerun"},
            {"id": "e6", "source": "step-analyze-1", "target": "step-analyze-distinct", "type": "command", "label": "next"},
            {"id": "e7", "source": "step-analyze-2", "target": "approval-gate-1", "type": "approval-wait", "label": "await gate"},
        ],
    }
    return spec, rid


def test_patchbay_session_graph_repeated_work_replay_and_kg() -> None:
    spec, rid = _sample_spec()
    env = build_patchbay_session_graph(spec)
    data = env["facets"]["patchbay_session_graph"]["data"]
    assert data["data_only"] is True
    assert data["executable"] is False
    assert data["receipt_count"] == 1
    assert data["receipts"][0]["checksum_verified"] is True

    graph = data["graph"]
    assert graph["schema"] == PATCHBAY_GRAPH_SCHEMA
    assert graph["acyclic"] is True
    assert graph["node_counts"] == {"step": 4, "agent": 2, "approval": 1}
    assert graph["edge_counts"] == {"delegation": 2, "command": 4, "approval-wait": 1}
    assert len(graph["topological_order"]) == 7

    rep = data["repeated_work"]
    assert rep["detected"] is True
    assert rep["group_count"] == 1
    assert rep["duplicate_step_count"] == 1
    assert rep["wasted_duration_ms"] == 180.0
    assert rep["groups"][0]["node_ids"] == ["step-analyze-1", "step-analyze-2"]

    replay = build_patchbay_replay_export(spec)
    assert replay["schema"] == PATCHBAY_REPLAY_SCHEMA
    assert replay["data_only"] is True
    assert replay["executable"] is False
    assert replay["scrub_index"]["total_frames"] == len(replay["frames"])
    assert len(replay["scrub_index"]["markers"]["repeated_work"]) == 1
    assert len(replay["scrub_index"]["markers"]["approval-wait"]) == 1
    assert patchbay_replay_digest(replay) == patchbay_replay_digest(build_patchbay_replay_export(spec))

    bundle = pack_gov_bundle([env], case_id="session-alpha-01")
    inspect_gov_bundle(bundle, verify=True)
    kg = export_knowledge_graph_triples(bundle)
    assert kg["schema"] == "gov_core.kg_triples/1"
    preds = {t["predicate"] for t in kg["triples"]}
    assert {"has_patchbay_session", "has_node_type", "delegation", "command", "approval_wait", "repeats_work_key", "has_receipt_ref"} <= preds
    assert any(t["object"] == rid for t in kg["triples"])


def test_patchbay_compose_receipt_only_ingestion() -> None:
    rec1 = _sealed_compose_receipt([
        {"step_id": "s1", "harness": "agent-one", "args": ["run", "a"]},
        {"step_id": "s2", "harness": "agent-two", "args": ["run", "b"]},
    ], recipe_id="generic-recipe-1")
    rec2 = _sealed_compose_receipt([
        {"step_id": "s1", "harness": "agent-one", "args": ["run", "a"]},
    ], recipe_id="generic-recipe-2")
    env = build_patchbay_session_graph({"session_id": "receipt-only-01", "receipts": [rec1, rec2]})
    data = env["facets"]["patchbay_session_graph"]["data"]
    assert data["graph"]["node_counts"] == {"step": 3, "agent": 2, "approval": 0}
    assert data["graph"]["edge_counts"] == {"delegation": 3, "command": 1, "approval-wait": 0}
    assert data["repeated_work"]["detected"] is True
    assert data["repeated_work"]["duplicate_step_count"] == 1


def test_patchbay_inert_data_never_executed_and_redacts_local_paths() -> None:
    rec = _sealed_compose_receipt([{"step_id": "s1", "harness": "agent-a", "args": ["ok"]}])
    rid = rec["receipt_id"]
    spec = {
        "session_id": "inert-check-01",
        "receipts": [rec],
        "nodes": [
            {
                "id": "s1",
                "type": "step",
                "label": "eval('boom') <script>alert(1)</script> from /home/alice/secret.txt",
                "step_key": "check",
                "inputs": {"cmd": "$(whoami)"},
                "receipt_id": rid,
            }
        ],
        "edges": [],
    }
    env = build_patchbay_session_graph(spec)
    data = env["facets"]["patchbay_session_graph"]["data"]
    assert "/home/alice" not in data["graph"]["nodes"][0]["label"]
    assert "<path>" in data["graph"]["nodes"][0]["label"]
    assert data["flagged_inert_patterns"]
    pats = data["flagged_inert_patterns"][0]["patterns"]
    assert "python_eval_exec" in pats
    assert "html_script_tag" in pats


def test_patchbay_negative_cycle_fails_closed() -> None:
    rec = _sealed_compose_receipt([{"step_id": "a", "harness": "agent-x", "args": []}])
    rid = rec["receipt_id"]
    spec = {
        "session_id": "cycle-01",
        "receipts": [rec],
        "nodes": [
            {"id": "a", "type": "step", "label": "A", "receipt_id": rid},
            {"id": "b", "type": "step", "label": "B", "receipt_id": rid},
            {"id": "c", "type": "approval", "label": "C", "status": "pending"},
        ],
        "edges": [
            {"id": "e1", "source": "a", "target": "b", "type": "command"},
            {"id": "e2", "source": "b", "target": "c", "type": "approval-wait"},
            {"id": "e3", "source": "c", "target": "a", "type": "delegation"},
        ],
    }
    with pytest.raises(TargetFailure) as exc:
        build_patchbay_session_graph(spec)
    assert exc.value.failure_kind == "integrity"
    assert exc.value.integrity_check == "acyclic_dag"
    assert "cycle" in exc.value.reason.lower()

    # Self-loop must also fail closed.
    self_loop = {
        "session_id": "self-loop-01",
        "receipts": [rec],
        "nodes": [{"id": "a", "type": "step", "label": "A", "receipt_id": rid}],
        "edges": [{"id": "e1", "source": "a", "target": "a", "type": "command"}],
    }
    with pytest.raises(TargetFailure) as exc2:
        build_patchbay_session_graph(self_loop)
    assert exc2.value.integrity_check == "acyclic_dag"


def test_patchbay_negative_missing_and_tampered_receipt_fail_closed(tmp_path: Path) -> None:
    # 1. No receipts at all when require_receipts defaults to True.
    with pytest.raises(TargetFailure) as exc1:
        build_patchbay_session_graph({
            "session_id": "no-receipt-01",
            "nodes": [{"id": "s1", "type": "step", "label": "Step 1"}],
            "edges": [],
        })
    assert exc1.value.failure_kind == "integrity"
    assert exc1.value.integrity_check == "receipt_present"

    # 2. Missing receipt file reference.
    with pytest.raises(TargetFailure) as exc2:
        build_patchbay_session_graph(
            {
                "session_id": "missing-file-01",
                "receipt_files": ["does_not_exist.json"],
                "nodes": [{"id": "s1", "type": "step", "label": "Step 1", "receipt_ref": "does_not_exist.json"}],
                "edges": [],
            },
            base_dir=tmp_path,
        )
    assert exc2.value.failure_kind == "integrity"
    assert "missing" in exc2.value.reason.lower()

    # 3. Node references unknown receipt ID not present in loaded receipts.
    rec = _sealed_compose_receipt([{"step_id": "s1", "harness": "agent-a", "args": []}])
    with pytest.raises(TargetFailure) as exc3:
        build_patchbay_session_graph({
            "session_id": "unknown-ref-01",
            "receipts": [rec],
            "nodes": [{"id": "s1", "type": "step", "label": "Step 1", "receipt_id": "compb:" + "0" * 64}],
            "edges": [],
        })
    assert exc3.value.failure_kind == "integrity"
    assert exc3.value.integrity_check == "node_receipt_present"

    # 4. Step node omits receipt_id even when another receipt exists.
    with pytest.raises(TargetFailure) as exc4:
        build_patchbay_session_graph({
            "session_id": "step-omits-receipt-01",
            "receipts": [rec],
            "nodes": [{"id": "s1", "type": "step", "label": "Step 1"}],
            "edges": [],
        })
    assert exc4.value.failure_kind == "integrity"
    assert exc4.value.integrity_check == "step_receipt_required"

    # 5. Tampered compose receipt checksum fails closed.
    tampered = json.loads(json.dumps(rec))
    tampered["steps"][0]["step_id"] = "tampered-step"
    with pytest.raises(TargetFailure) as exc5:
        build_patchbay_session_graph({
            "session_id": "tampered-receipt-01",
            "receipts": [tampered],
            "nodes": [{"id": "s1", "type": "step", "label": "Step 1", "receipt_id": tampered["receipt_id"]}],
            "edges": [],
        })
    assert exc5.value.failure_kind == "integrity"
    assert exc5.value.integrity_check == "receipt_id"

    # 6. Receipt path traversal escapes base_dir -> refused.
    with pytest.raises(TargetFailure) as exc6:
        build_patchbay_session_graph(
            {
                "session_id": "escape-01",
                "receipt_files": ["../outside.json"],
                "nodes": [],
                "edges": [],
            },
            base_dir=tmp_path,
        )
    assert exc6.value.failure_kind == "access"


def test_patchbay_negative_schema_validation_fails_closed() -> None:
    rec = _sealed_compose_receipt([{"step_id": "s1", "harness": "agent-a", "args": []}])
    rid = rec["receipt_id"]
    # Invalid node type
    with pytest.raises(TargetFailure) as exc1:
        build_patchbay_session_graph({
            "session_id": "bad-node-01",
            "receipts": [rec],
            "nodes": [{"id": "x", "type": "exec", "label": "bad", "receipt_id": rid}],
            "edges": [],
        })
    assert exc1.value.failure_kind == "malformed"

    # Invalid edge type
    with pytest.raises(TargetFailure) as exc2:
        build_patchbay_session_graph({
            "session_id": "bad-edge-01",
            "receipts": [rec],
            "nodes": [
                {"id": "a", "type": "agent", "label": "A"},
                {"id": "b", "type": "step", "label": "B", "receipt_id": rid},
            ],
            "edges": [{"id": "e1", "source": "a", "target": "b", "type": "shell"}],
        })
    assert exc2.value.failure_kind == "malformed"

    # Dangling edge target
    with pytest.raises(TargetFailure) as exc3:
        build_patchbay_session_graph({
            "session_id": "dangling-01",
            "receipts": [rec],
            "nodes": [{"id": "a", "type": "agent", "label": "A"}],
            "edges": [{"id": "e1", "source": "a", "target": "missing", "type": "delegation"}],
        })
    assert exc3.value.failure_kind == "malformed"

    # Non-strict bool for require_receipts
    with pytest.raises(TargetFailure) as exc4:
        build_patchbay_session_graph({
            "session_id": "bad-bool-01",
            "require_receipts": "false",
            "nodes": [],
            "edges": [],
        })
    assert exc4.value.failure_kind == "malformed"


def test_patchbay_cli_fixture_and_fail_closed_exits(tmp_path: Path) -> None:
    cli = HARNESS_ROOT / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
    manifest = HARNESS_ROOT / "fixtures" / "patchbay_manifest.json"

    p_sum = subprocess.run(
        [sys.executable, str(cli), "patchbay-graph", str(manifest), "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_sum.returncode == 0, p_sum.stderr
    summary = json.loads(p_sum.stdout)
    assert summary["session_id"] == "session-patchbay-01"
    assert summary["repeated_work"]["group_count"] == 1
    assert summary["data_only"] is True
    assert summary["executable"] is False
    assert summary["kg_triples_count"] > 0

    p_rep = subprocess.run(
        [sys.executable, str(cli), "patchbay-replay", str(manifest)],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_rep.returncode == 0, p_rep.stderr
    replay = json.loads(p_rep.stdout)
    assert replay["schema"] == PATCHBAY_REPLAY_SCHEMA
    assert replay["scrub_index"]["total_frames"] == len(replay["frames"])
    assert replay["executable"] is False

    # Cycle fails closed with exit code 2
    cyc_manifest = tmp_path / "cycle.json"
    rec = _sealed_compose_receipt([{"step_id": "a", "harness": "agent-x", "args": []}])
    cyc_manifest.write_text(
        json.dumps({
            "session_id": "cli-cycle-01",
            "receipts": [rec],
            "nodes": [
                {"id": "a", "type": "step", "label": "A", "receipt_id": rec["receipt_id"]},
                {"id": "b", "type": "step", "label": "B", "receipt_id": rec["receipt_id"]},
            ],
            "edges": [
                {"id": "e1", "source": "a", "target": "b", "type": "command"},
                {"id": "e2", "source": "b", "target": "a", "type": "command"},
            ],
        }),
        encoding="utf-8",
    )
    p_cyc = subprocess.run(
        [sys.executable, str(cli), "patchbay-graph", str(cyc_manifest)],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_cyc.returncode == 2
    err_cyc = json.loads(p_cyc.stderr)
    assert err_cyc["failure_kind"] == "integrity"
    assert err_cyc["integrity_check"] == "acyclic_dag"

    # Missing receipt fails closed with exit code 2
    miss_manifest = tmp_path / "missing_receipt.json"
    miss_manifest.write_text(
        json.dumps({
            "session_id": "cli-missing-01",
            "receipt_files": ["nonexistent_receipt.json"],
            "nodes": [{"id": "s1", "type": "step", "label": "S1", "receipt_ref": "nonexistent_receipt.json"}],
            "edges": [],
        }),
        encoding="utf-8",
    )
    p_miss = subprocess.run(
        [sys.executable, str(cli), "patchbay-graph", str(miss_manifest)],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_miss.returncode == 2
    err_miss = json.loads(p_miss.stderr)
    assert err_miss["failure_kind"] == "integrity"

    # Unverified compb receipt fails closed with exit code 2 when require_receipts=True
    unv_manifest = tmp_path / "unverified_receipt.json"
    fake_compb = "compb:" + "a" * 64
    unv_manifest.write_text(
        json.dumps({
            "session_id": "cli-unverified-01",
            "require_receipts": True,
            "receipts": [{"receipt_id": fake_compb, "schema": "generic_receipt/1"}],
            "nodes": [{"id": "s1", "type": "step", "label": "S1", "inputs": {"k": 1}, "receipt_id": fake_compb}],
            "edges": [],
        }),
        encoding="utf-8",
    )
    p_unv = subprocess.run(
        [sys.executable, str(cli), "patchbay-graph", str(unv_manifest)],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_unv.returncode == 2
    err_unv = json.loads(p_unv.stderr)
    assert err_unv["failure_kind"] == "integrity"
    assert err_unv["integrity_check"] == "receipt_checksum_verified"


def test_patchbay_unverified_receipt_rejected_and_absence_not_claimable(tmp_path: Path) -> None:
    fake_compb = "compb:" + "b" * 64
    unrelated_payload = {"note": "unrelated"}
    unrelated_sha = sha256_hex(canonical_json(unrelated_payload))

    # 1. Unverified compb receipt (even with an unrelated verified payload sha256) rejected when require_receipts=True.
    with pytest.raises(TargetFailure) as exc1:
        build_patchbay_session_graph({
            "session_id": "unv-compb-01",
            "require_receipts": True,
            "receipts": [{
                "receipt_id": fake_compb,
                "schema": "generic_receipt/1",
                "sha256": unrelated_sha,
                "payload": unrelated_payload,
            }],
            "nodes": [{"id": "s1", "type": "step", "label": "S1", "inputs": {"x": 1}, "receipt_id": fake_compb}],
            "edges": [],
        })
    assert exc1.value.failure_kind == "integrity"
    assert exc1.value.integrity_check == "receipt_checksum_verified"

    # 2. Unverified bare sha256 receipt (no payload to hash) rejected when require_receipts=True.
    bare_sha = "c" * 64
    with pytest.raises(TargetFailure) as exc2:
        build_patchbay_session_graph({
            "session_id": "unv-sha-01",
            "require_receipts": True,
            "receipts": [{"receipt_id": bare_sha, "sha256": bare_sha}],
            "nodes": [{"id": "s1", "type": "step", "label": "S1", "inputs": {"x": 1}, "receipt_id": bare_sha}],
            "edges": [],
        })
    assert exc2.value.failure_kind == "integrity"
    assert exc2.value.integrity_check == "receipt_checksum_verified"

    # 3. Lazy node receipt_ref pointing to an unverified receipt file is allowed ONLY when require_receipts=False,
    #    with partial coverage and absence_claimable=False.
    lazy_file = tmp_path / "unverified.json"
    lazy_file.write_text(json.dumps({"receipt_id": fake_compb, "schema": "generic_receipt/1"}), encoding="utf-8")
    env_unv = build_patchbay_session_graph(
        {
            "session_id": "unv-lazy-01",
            "require_receipts": False,
            "nodes": [{"id": "s1", "type": "step", "label": "S1", "inputs": {"x": 1}, "receipt_ref": "unverified.json"}],
            "edges": [],
        },
        base_dir=tmp_path,
    )
    facet = env_unv["facets"]["patchbay_session_graph"]
    assert facet["coverage"]["status"] == "partial"
    assert facet["coverage"]["absence_claimable"] is False
    assert facet["data"]["unverified_receipt_count"] == 1
    assert facet["data"]["absence_claimable"] is False
    assert env_unv["facets"]["patchbay_replay_export"]["coverage"]["absence_claimable"] is False

    # Same lazy unverified file with require_receipts=True fails closed.
    valid_rec = _sealed_compose_receipt([{"step_id": "s0", "harness": "agent-a", "args": ["ok"]}])
    with pytest.raises(TargetFailure) as exc4:
        build_patchbay_session_graph(
            {
                "session_id": "unv-lazy-strict-01",
                "require_receipts": True,
                "receipts": [valid_rec],
                "nodes": [{"id": "s1", "type": "step", "label": "S1", "inputs": {"x": 1}, "receipt_ref": "unverified.json"}],
                "edges": [],
            },
            base_dir=tmp_path,
        )
    assert exc4.value.failure_kind == "integrity"
    assert exc4.value.integrity_check == "receipt_checksum_verified"


def test_patchbay_missing_inputs_unknown_and_not_grouped_as_repeated_work() -> None:
    rec = _sealed_compose_receipt([
        {"step_id": "s1", "harness": "agent-a"},
        {"step_id": "s2", "harness": "agent-a"},
    ])
    rid = rec["receipt_id"]

    # Explicit graph: two steps share step_key="analyze" but omit/null/blank inputs -> unknown, NOT grouped!
    env = build_patchbay_session_graph({
        "session_id": "missing-inputs-01",
        "receipts": [rec],
        "nodes": [
            {"id": "s1", "type": "step", "label": "Analyze 1", "step_key": "analyze", "receipt_id": rid},
            {"id": "s2", "type": "step", "label": "Analyze 2", "step_key": "analyze", "inputs": None, "receipt_id": rid},
            {"id": "s3", "type": "step", "label": "Analyze 3", "step_key": "analyze", "inputs_hash": "  ", "receipt_id": rid},
        ],
        "edges": [],
    })
    facet = env["facets"]["patchbay_session_graph"]
    data = facet["data"]
    assert data["repeated_work"]["detected"] is False
    assert data["repeated_work"]["group_count"] == 0
    assert data["repeated_work"]["unknown_inputs_step_count"] == 3
    assert set(data["repeated_work"]["unknown_inputs_node_ids"]) == {"s1", "s2", "s3"}
    for n in data["graph"]["nodes"]:
        assert n["inputs_state"] == "unknown"
        assert n["inputs_hash"] is None
        assert n["work_key"] is None
    assert facet["coverage"]["status"] == "partial"
    assert facet["coverage"]["absence_claimable"] is False
    assert data["absence_claimable"] is False
    assert env["facets"]["patchbay_replay_export"]["coverage"]["absence_claimable"] is False

    # Receipt-only fallback with missing inputs & empty args also marks unknown and does not group.
    env_fb = build_patchbay_session_graph({"session_id": "missing-inputs-fb-01", "receipts": [rec]})
    fb_data = env_fb["facets"]["patchbay_session_graph"]["data"]
    assert fb_data["repeated_work"]["detected"] is False
    assert fb_data["repeated_work"]["unknown_inputs_step_count"] == 2
    assert env_fb["facets"]["patchbay_session_graph"]["coverage"]["absence_claimable"] is False


def test_patchbay_malformed_inputs_hash_treated_unknown_no_grouping() -> None:
    rec = _sealed_compose_receipt([{"step_id": "s1", "harness": "agent-a", "args": ["ok"]}])
    rid = rec["receipt_id"]
    malformed_values: list[object] = [
        "unknown",
        "not-a-digest",
        "sha256:short",
        True,
        False,
        123,
        0,
        3.14,
        ["abc"],
        {"h": "abc"},
    ]
    nodes = [
        {
            "id": f"m-{idx:02d}",
            "type": "step",
            "label": f"Malformed {idx}",
            "step_key": "analyze",
            "inputs_hash": val,
            "receipt_id": rid,
        }
        for idx, val in enumerate(malformed_values)
    ]
    # Include a duplicate non-digest string and bool AND an identical inputs dict to verify
    # malformed inputs_hash never collides and never silently falls back to inputs.
    nodes.append({"id": "m-dup-str", "type": "step", "label": "Dup str", "step_key": "analyze", "inputs_hash": "unknown", "receipt_id": rid})
    nodes.append({"id": "m-dup-bool", "type": "step", "label": "Dup bool", "step_key": "analyze", "inputs_hash": True, "receipt_id": rid})
    nodes.append({"id": "m-fallback-a", "type": "step", "label": "No fallback A", "step_key": "analyze", "inputs_hash": "n/a", "inputs": {"k": 1}, "receipt_id": rid})
    nodes.append({"id": "m-fallback-b", "type": "step", "label": "No fallback B", "step_key": "analyze", "inputs_hash": 42, "inputs": {"k": 1}, "receipt_id": rid})

    env = build_patchbay_session_graph({"session_id": "malformed-hash-01", "receipts": [rec], "nodes": nodes, "edges": []})
    facet = env["facets"]["patchbay_session_graph"]
    data = facet["data"]
    assert data["repeated_work"]["detected"] is False
    assert data["repeated_work"]["group_count"] == 0
    assert data["repeated_work"]["unknown_inputs_step_count"] == len(nodes)
    assert facet["coverage"]["status"] == "partial"
    assert facet["coverage"]["absence_claimable"] is False
    assert data["absence_claimable"] is False
    for n in data["graph"]["nodes"]:
        assert n["inputs_state"] == "unknown"
        assert n["inputs_hash"] is None
        assert n["work_key"] is None

    # Valid 64-hex and prefixed sha256:<64hex> digests still normalize and detect repeated work.
    valid_hex = "a" * 64
    env_ok = build_patchbay_session_graph({
        "session_id": "valid-hash-01",
        "receipts": [rec],
        "nodes": [
            {"id": "v1", "type": "step", "label": "Valid 1", "step_key": "analyze", "inputs_hash": valid_hex.upper(), "receipt_id": rid},
            {"id": "v2", "type": "step", "label": "Valid 2", "step_key": "analyze", "inputs_hash": f"sha256:{valid_hex}", "receipt_id": rid},
        ],
        "edges": [],
    })
    ok_data = env_ok["facets"]["patchbay_session_graph"]["data"]
    assert ok_data["repeated_work"]["detected"] is True
    assert ok_data["repeated_work"]["group_count"] == 1
    assert ok_data["repeated_work"]["unknown_inputs_step_count"] == 0
    assert ok_data["absence_claimable"] is True

