"""Integration tests for Strata #3 Item 2: dual-surface wiring, strict wrapper, CLI, KG recipe, fixture & CARD parity."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_CTX_TOOLS = _REPO_ROOT / "harness-context-economizer" / "_tools"
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
if str(_CTX_TOOLS) not in sys.path:
    sys.path.insert(0, str(_CTX_TOOLS))

from _compose import slot_protection as sp  # noqa: E402
from ctx_core import evaluate_slot_protection_manifest, run_slot_protection_manifest  # noqa: E402

_FIXTURE = _REPO_ROOT / "harness-context-economizer" / "fixtures" / "slot_protection_manifest.json"
_RECIPE = _REPO_ROOT / "recipes" / "slot_protection_kg_chain.json"
_CLI = _REPO_ROOT / "harness-context-economizer" / ".agents" / "skills" / "token-economizer" / "scripts" / "ctx_cli.py"


def test_fixture_cases_dual_surface_wiring_and_kg_export() -> None:
    report = run_slot_protection_manifest(_FIXTURE, as_of_utc="2026-12-26T12:00:00Z")
    assert report["case_id"] == "Case-SlotProtect-1"
    assert report["absence_claimable"] is False
    assert set(report["wired_surfaces"]) == {"context_economizer", "patchbay_session_graph"}
    assert set(report["de_scoped_surfaces"]) == {
        "live_model_gateway",
        "live_kv_cache_allocator",
        "live_streaming_scheduler",
    }
    assert report["unwired_surfaces_status"] == {
        "live_model_gateway": "unknown",
        "live_kv_cache_allocator": "unknown",
        "live_streaming_scheduler": "unknown",
    }

    by_id = {c["case_id"]: c for c in report["cases"]}

    # (a) Side summary & triage never evicts main working set
    a = by_id["case-a-side-summary-protects-main"]
    assert a["surface"] == "context_economizer"
    assert a["verdict"] == "protected"
    assert a["main_protected"] is True
    assert a["main_evictions_by_side"] == 0
    assert a["main_hits"] == 1
    assert a["side_eviction_count"] >= 3
    assert "sess-subject-main-1" in a["slots"]["slot-0"]["residents"]
    assert a["context_economizer_budget"]["absence_claimable"] is False

    # (b) Patchbay session graph: parallel shared-prefix pays once with per-step share + side approval isolated
    b = by_id["case-b-parallel-shared-prefix-pays-once"]
    assert b["surface"] == "patchbay_session_graph"
    assert b["verdict"] == "protected"
    assert b["main_protected"] is True
    assert b["main_evictions_by_side"] == 0
    assert b["shared_prefix_batch_count"] == 1
    batch = b["shared_prefix_batches"][0]
    assert batch["batching_applied"] is True
    assert batch["shared_prefix_charge_count"] == 1
    assert batch["shared_prefix_paid_once"] == 1200
    assert batch["saved_tokens"] == 2400
    assert batch["per_step_shared_share"] == 400.0
    assert b["total_shared_prefix_saved_tokens"] == 2400
    assert b["patchbay_annotations"]["shared_prefix_groups"][0]["saved_tokens"] == 2400
    assert b["patchbay_annotations"]["absence_claimable"] is False
    # Approval node routed strictly to side slot
    appr_node = next(n for n in b["patchbay_annotations"]["node_slot_assignments"] if n["request_id"] == "pb-approval-triage-1")
    assert appr_node["effective_role"] == "side"
    assert appr_node["assigned_slot_id"] == "slot-side-1"

    # (c) LRU + Strata #1 protects recent main in slot-0, evicts older main in slot-main-1
    c = by_id["case-c-lru-protects-recent-main"]
    assert c["verdict"] == "protected"
    assert c["main_protected"] is True
    assert c["main_evictions_by_side"] == 0
    assert c["main_eviction_count"] == 1
    assert c["evictions"][0]["slot_id"] == "slot-main-1"
    assert c["evictions"][0]["evicted_session_id"] == "sess-subject-main-older"
    assert c["evictions"][0]["eviction_policy"] == "strata1_residency"
    assert c["evictions"][0]["strata1_plan_seal"].startswith("rspl:")
    assert "sess-subject-main-recent" in c["slots"]["slot-0"]["residents"]

    # (d) Oversize side reclassified to main + main-label side denied protection
    d = by_id["case-d-oversize-side-reclassified"]
    assert d["verdict"] == "protected"
    assert d["oversize_side_reclassified_count"] == 1
    assert d["main_protection_denied_count"] == 1
    assert d["reclassified_count"] == 2
    assert d["label_contradicts_shape"] is True

    # (e) Lookup miss reads unknown/partial with absence_claimable=false
    e = by_id["case-e-miss-reads-unknown"]
    assert e["verdict"] == "partial"
    assert e["unresident_misses"] == 1
    assert e["miss_status"] == "unknown"
    assert e["label_contradicts_shape"] is True
    assert e["absence_claimable"] is False

    # (f) Side slot overflow rejected, never spills into main
    f = by_id["case-f-side-overflow-no-spill"]
    assert f["verdict"] == "partial"
    assert f["admit_rejected_count"] == 1
    assert f["main_evictions_by_side"] == 0
    assert f["main_hits"] == 1

    # KG export: code-derived counts, source_rederived, verbatim verdicts & absence_claimable=false
    kg = report["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert report["kg_triples_count"] == kg["triple_count"]
    assert kg["absence_claimable"] is False
    assert {t["object"] for t in kg["triples"] if t["predicate"] == "slot_protection_export_verification"} == {
        "source_rederived"
    }
    assert {t["object"] for t in kg["triples"] if t["predicate"] == "slot_protection_verdict"} == {
        "protected",
        "partial",
    }
    assert {t["object"] for t in kg["triples"] if t["predicate"] == "slot_protection_absence_claimable"} == {"false"}
    assert {t["object"] for t in kg["triples"] if t["predicate"] == "slot_protection_main_evictions_by_side"} == {"0"}


def test_wrapper_manifest_strictness_and_policy_floors() -> None:
    base = json.loads(_FIXTURE.read_text(encoding="utf-8"))

    # Duplicate case_id rejected
    dup = copy.deepcopy(base)
    dup["cases"].append(copy.deepcopy(dup["cases"][0]))
    with pytest.raises(sp.SlotProtectionFailure, match="duplicate_case_id"):
        evaluate_slot_protection_manifest(dup, as_of_utc="2026-12-26T12:00:00Z")

    # Unknown manifest key rejected
    uk_m = copy.deepcopy(base)
    uk_m["evict_main"] = True
    with pytest.raises(sp.SlotProtectionFailure, match="unknown_key"):
        evaluate_slot_protection_manifest(uk_m, as_of_utc="2026-12-26T12:00:00Z")

    # Unknown case keys rejected
    for bad_key in ("evict_main", "share_all", "ignore_slots", "mystery_flag"):
        uk_c = copy.deepcopy(base)
        uk_c["cases"][0][bad_key] = True
        with pytest.raises(sp.SlotProtectionFailure, match="unknown_key"):
            evaluate_slot_protection_manifest(uk_c, as_of_utc="2026-12-26T12:00:00Z")

    # Unsupported surface rejected
    bad_surf = copy.deepcopy(base)
    bad_surf["cases"][0]["surface"] = "live_model_gateway"
    with pytest.raises(sp.SlotProtectionFailure, match="unsupported_surface"):
        evaluate_slot_protection_manifest(bad_surf, as_of_utc="2026-12-26T12:00:00Z")

    # Wrong types rejected (not coerced via str())
    bad_cid = copy.deepcopy(base)
    bad_cid["case_id"] = 999
    with pytest.raises(sp.SlotProtectionFailure, match="type_error"):
        evaluate_slot_protection_manifest(bad_cid, as_of_utc="2026-12-26T12:00:00Z")

    bad_inner = copy.deepcopy(base)
    bad_inner["cases"][0]["case_id"] = False
    with pytest.raises(sp.SlotProtectionFailure, match="type_error"):
        evaluate_slot_protection_manifest(bad_inner, as_of_utc="2026-12-26T12:00:00Z")


def test_cli_recipe_counts_and_card_parity(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(_CLI), "slot-protect", str(_FIXTURE), "--as-of", "2026-12-26T12:00:00Z", "--detail", "summary"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)
    assert out["case_id"] == "Case-SlotProtect-1"
    assert out["absence_claimable"] is False

    # Validate & run KG recipe
    subprocess.run(
        [sys.executable, str(_REPO_ROOT / "_compose" / "compose_cli.py"), "validate-recipe", str(_RECIPE)],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    run_dir = tmp_path / "sp_run"
    receipt_path = run_dir / "receipt.json"
    subprocess.run(
        [
            sys.executable,
            str(_REPO_ROOT / "_compose" / "compose_cli.py"),
            "run",
            str(_RECIPE),
            "--run-dir",
            str(run_dir),
            "-o",
            str(receipt_path),
            "--detail",
            "summary",
        ],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    insp = json.loads(
        subprocess.run(
            [
                sys.executable,
                str(_REPO_ROOT / "_compose" / "compose_cli.py"),
                "inspect-receipt",
                str(receipt_path),
                "--run-dir",
                str(run_dir),
            ],
            cwd=str(_REPO_ROOT),
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    assert insp["verified"] is True
    assert insp["recipe_id"] == "slot_protection_kg_chain"
    assert "conn:context-economizer-slot-protection-manifest-json" in insp["connections_used"]

    # CARD parity & wired/de-scoped limitation assertions
    c1 = (_REPO_ROOT / "harness-context-economizer" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-context-economizer.md").read_text(encoding="utf-8")
    assert c1 == c2
    for phrase in (
        "slot-protect",
        "context_economizer",
        "patchbay_session_graph",
        "live_model_gateway",
        "live_kv_cache_allocator",
        "live_streaming_scheduler",
        "absence_claimable: false",
        "recipes/slot_protection_kg_chain.json",
        "source_rederived",
    ):
        assert phrase in c1

    # Derived counts synced with repo reality
    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    rec_count = len(list((_REPO_ROOT / "recipes").glob("*.json")))
    agents_txt = (_REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    arch_txt = (_REPO_ROOT / "_compose" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert f"`{conns['connection_count']}` entries" in agents_txt
    assert f"`{conns['connection_count']}` `connections.json` bindings" in arch_txt
    assert f"`{rec_count}` multi-harness recipes" in arch_txt
