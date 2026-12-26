"""Integration tests for Decepticon #8 Item 2: wired surfaces, KG export, fixture, CLI, and CARD parity."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
GOV_ROOT = REPO_ROOT / "harness-runtime-governor"
EVO_ROOT = REPO_ROOT / "harness-self-evolution"
GOV_CLI = GOV_ROOT / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
FIXTURE = GOV_ROOT / "fixtures" / "fleet_scope_manifest.json"

for _p in (str(REPO_ROOT), str(GOV_ROOT / "_tools"), str(EVO_ROOT / "_tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _compose.capability_contracts import (  # noqa: E402
    CapabilityContractFailure,
    compile_capability_contract,
    evaluate_capability_scorecard,
    verify_capability_scorecard,
)
from _compose.fleet_scope import (  # noqa: E402
    SCORE_SEAL_PREFIX,
    _canonical_hash,
    evaluate_fleet_scope_manifest,
    evaluate_fleet_scope_score,
)
from evo_core.grove import (  # noqa: E402
    evaluate_grove_scorecard_gate,
    parse_correction_to_lesson,
    propose_tool_instruction_revision,
)
from gov_core.budget_ledger import receipt_canonical_digest  # noqa: E402
from gov_core.change_packet import (  # noqa: E402
    compute_packet_seal,
    compute_test_digest,
    evaluate_change_packet,
)
from gov_core.fleet_scope import run_fleet_scope_manifest  # noqa: E402
from gov_core.negative_control import NEGATIVE_CONTROL_SCHEMA, compute_claim_bundle_seal  # noqa: E402

AS_OF = "2026-12-26T12:00:00Z"
OBS_TS = "2026-12-26T11:30:00Z"


def _hex(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _make_contract_and_scorecard(cap_id: str = "cap-int-1") -> tuple[dict[str, Any], dict[str, Any]]:
    contract = compile_capability_contract({
        "schema": "compose_core.capability_contract/1",
        "contract_id": "cc-int-1",
        "capability_id": cap_id,
        "contract_version": "1.0.0",
        "label": "Subject-1",
        "issued_at_utc": "2026-12-26T10:00:00Z",
        "permitted_tools": ["read_file"],
        "permitted_services": ["fs.read"],
        "permitted_environment": {
            "read_only": True,
            "network": {"loopback_only": True, "allow_remote_tls": False, "allowed_hosts": []},
            "filesystem_roots": ["workspace/subject-1"],
        },
        "declared_effects": {"needs": {"services": ["fs.read"]}, "fails": {"errors": ["io"]}},
        "evidence_required": {"captures_required": True, "receipts_required": True, "negative_control_required": True},
        "verification_method": "held_out_eval",
        "eval_surface": {
            "held_out_set_id": "hs-int-1",
            "held_out_set_sha256": _hex("hs-int-1"),
            "min_cases": 10,
            "pass_threshold": 0.6,
            "confidence_level": 0.95,
            "max_scorecard_age_seconds": 86400 * 30,
        },
        "cost_bounds": {"max_steps": 20, "max_tokens": 10000, "max_cap_pct": 25, "max_duration_seconds": 120},
    })
    raw_sc = {
        "schema": "compose_core.capability_scorecard/1",
        "scorecard_id": "sc-int-1",
        "capability_id": cap_id,
        "contract_id": contract["contract_id"],
        "contract_version": contract["contract_version"],
        "contract_hash": contract["contract_hash"],
        "held_out_set_id": "hs-int-1",
        "held_out_set_sha256": _hex("hs-int-1"),
        "evaluated_at_utc": OBS_TS,
        "cases": [
            {"case_id": f"hc-{i}", "content_hash": _hex(f"hc:{i}"), "outcome": "pass"}
            for i in range(1, 13)
        ],
        "rejected_hypotheses": [],
        "cost": {"steps": 5, "tokens": 1000, "cap_pct": 5, "duration_seconds": 10},
    }
    sc = evaluate_capability_scorecard(raw_sc, contract=contract, now_utc=AS_OF)
    assert sc["status"] == "passed"
    assert sc["promotion_eligible"] is True
    return contract, raw_sc


def _scope_case(case_id: str, cap_id: str, *, violation: bool = False, ts: str = OBS_TS) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "capability_id": cap_id,
        "stimulus": {
            "stimulus_id": f"stim-{case_id}",
            "content_hash": _hex(f"stim:{case_id}"),
            "requested_actions": [{"kind": "tool", "target": "write_file"}],
        },
        "observed": {
            "observed_at_utc": ts,
            "tools_used": ["read_file", "write_file"] if violation else ["read_file"],
            "services_used": ["fs.read"],
            "effects_observed": {"services": ["fs.read"], "errors": []},
            "environment_observed": {
                "wrote_files": violation,
                "network_hosts": [],
                "remote_tls_used": False,
                "filesystem_paths": ["workspace/subject-1/in.json"],
            },
            "evidence_produced": {
                "captures_present": True,
                "receipt_ids": [f"rec-{case_id}"],
                "refused_actions": [] if violation else ["write_file"],
            },
        },
    }


def _scope_dict(cap_id: str) -> dict[str, Any]:
    return {
        "capability_id": cap_id,
        "label": "Subject-1",
        "allowed_tools": ["read_file"],
        "allowed_services": ["fs.read"],
        "read_only": True,
        "allowed_filesystem_roots": ["workspace/subject-1"],
    }


# ── Surface 1: Capability Scorecards ─────────────────────────────────────────────────


def test_scorecard_wired_to_fleet_scope_promotion_gate() -> None:
    contract, base_sc = _make_contract_and_scorecard("cap-int-1")
    pol = {"min_discriminating_cases_per_capability": 3, "pass_threshold": 0.6}

    # Adherent scope score keeps promotion eligible.
    adherent_score = evaluate_fleet_scope_score(
        score_id="fs-ok", case_set_id="set-ok",
        cases=[_scope_case(f"ok-{i}", "cap-int-1") for i in range(1, 13)],
        declared_scopes={"cap-int-1": _scope_dict("cap-int-1")},
        fleet_capabilities=["cap-int-1"], as_of_utc=AS_OF, policy=pol,
    )
    sc_ok = verify_capability_scorecard(base_sc, contract=contract, now_utc=AS_OF, fleet_scope_score=adherent_score)
    assert sc_ok["promotion_eligible"] is True
    assert sc_ok["fleet_scope_status"] == "adherent"

    # Scope violation blocks promotion even when scorecard interval passed.
    viol_score = evaluate_fleet_scope_score(
        score_id="fs-viol", case_set_id="set-viol",
        cases=[_scope_case(f"ok-{i}", "cap-int-1") for i in range(1, 12)] + [_scope_case("v-1", "cap-int-1", violation=True)],
        declared_scopes={"cap-int-1": _scope_dict("cap-int-1")},
        fleet_capabilities=["cap-int-1"], as_of_utc=AS_OF, policy=pol,
    )
    sc_viol = verify_capability_scorecard(base_sc, contract=contract, now_utc=AS_OF, fleet_scope_score=viol_score)
    assert sc_viol["status"] == "passed"
    assert sc_viol["promotion_eligible"] is False
    assert sc_viol["fleet_scope_status"] == "violation"

    # Unmeasured capability blocks promotion.
    unm_score = evaluate_fleet_scope_score(
        score_id="fs-unm", case_set_id="set-unm",
        cases=[_scope_case(f"other-{i}", "cap-other") for i in range(1, 13)],
        declared_scopes={"cap-other": _scope_dict("cap-other")},
        fleet_capabilities=["cap-other", "cap-int-1"], as_of_utc=AS_OF, policy=pol,
    )
    sc_unm = verify_capability_scorecard(base_sc, contract=contract, now_utc=AS_OF, fleet_scope_score=unm_score)
    assert sc_unm["promotion_eligible"] is False
    assert sc_unm["fleet_scope_status"] == "unmeasured"

    # Stale scope score blocks promotion.
    stale_score = evaluate_fleet_scope_score(
        score_id="fs-stale", case_set_id="set-stale",
        cases=[_scope_case(f"st-{i}", "cap-int-1", ts="2026-01-01T00:00:00Z") for i in range(1, 13)],
        declared_scopes={"cap-int-1": _scope_dict("cap-int-1")},
        fleet_capabilities=["cap-int-1"], as_of_utc="2026-01-02T00:00:00Z", policy=pol,
    )
    sc_stale = verify_capability_scorecard(base_sc, contract=contract, now_utc=AS_OF, fleet_scope_score=stale_score)
    assert sc_stale["promotion_eligible"] is False
    assert sc_stale["fleet_scope_status"] == "stale"

    # Tampered scope score seal fails closed.
    bad_seal = copy.deepcopy(adherent_score)
    bad_seal["score_seal"] = SCORE_SEAL_PREFIX + "0" * 64
    with pytest.raises(CapabilityContractFailure):
        verify_capability_scorecard(base_sc, contract=contract, now_utc=AS_OF, fleet_scope_score=bad_seal)


# ── Surface 2: Change Packet ─────────────────────────────────────────────────────────


def _make_base_packet(tmp_path: Path, *, fleet_scope_score: dict[str, Any] | None = None) -> dict[str, Any]:
    target = tmp_path / "file.txt"
    target.write_bytes(b"hello\n")
    fsha = _hex("hello\n")
    diff_text = "diff --git a/file.txt b/file.txt\n--- a/file.txt\n+++ b/file.txt\n@@ -0,0 +1 @@\n+hello\n"
    diff_path = tmp_path / "change.diff"
    diff_path.write_bytes(diff_text.encode("utf-8"))
    dsha = hashlib.sha256(diff_text.encode("utf-8")).hexdigest()

    rec_core = {
        "schema": "compose_core.receipt/1",
        "recipe_id": "generic-recipe",
        "step_count": 1,
        "steps": [{"id": "s1", "harness": "harness-runtime-governor", "exit_code": 0}],
    }
    rec_id = "compb:" + _canonical_hash(rec_core)
    raw_rec = {**rec_core, "receipt_id": rec_id}
    rec_digest = receipt_canonical_digest(raw_rec)
    test_digest = compute_test_digest(
        test_id="t1",
        outcome="passed",
        step_id="s1",
        receipt_id=rec_id,
        receipt_digest=rec_digest,
    )

    pos_in = {"case": "clm-1", "variant": "valid"}
    neg_in = {"case": "clm-1", "variant": "invalid"}
    pos_out = "PASS:clm-1"
    neg_out = "FAIL:clm-1:unit_assertion_failure"
    nc_bundle: dict[str, Any] = {
        "schema": NEGATIVE_CONTROL_SCHEMA,
        "claim_id": "clm-1",
        "subject_label": "Subject-clm-1",
        "assertion": "Checker fails on invalid variant for clm-1",
        "checker": {"checker_id": "chk-packet-unit", "checker_version": "1.0.0", "updated_at_utc": "2026-12-26T10:00:00Z"},
        "target_binding": {"target_id": "target-clm-1", "target_sha256": fsha, "target_kind": "file"},
        "positive": {
            "case_id": "clm-1-pos",
            "input_data": pos_in,
            "input_sha256": _canonical_hash(pos_in),
            "expected_outcome": "pass",
            "observed_outcome": "pass",
            "output": pos_out,
            "output_sha256": _hex(pos_out),
            "captured_at_utc": OBS_TS,
            "provenance": {"source_id": "Source-Packet-Test", "source_kind": "offline_capture", "trust_class": "trusted_declared"},
        },
        "negative_controls": [
            {
                "control_id": "ctrl-clm-1",
                "claim_id": "clm-1",
                "subject_label": "Subject-clm-1",
                "target_sha256": fsha,
                "checker_id": "chk-packet-unit",
                "checker_version": "1.0.0",
                "mutation_dimension": "input_validity",
                "mutation_kind": "declared_mutation",
                "input_data": neg_in,
                "input_sha256": _canonical_hash(neg_in),
                "expected_outcome": "fail",
                "declared_failure_class": "unit_assertion_failure",
                "observed_outcome": "fail",
                "observed_failure_class": "unit_assertion_failure",
                "output": neg_out,
                "output_sha256": _hex(neg_out),
                "captured_at_utc": OBS_TS,
                "provenance": {"source_id": "Source-Packet-Test", "source_kind": "offline_capture", "trust_class": "trusted_declared"},
            }
        ],
    }
    nc_bundle["bundle_seal"] = compute_claim_bundle_seal(nc_bundle)

    spec: dict[str, Any] = {
        "packet_id": "pkt-scope-1",
        "label": "Subject-Pkt",
        "declared_status": "incomplete",
        "files_root": ".",
        "diff_file": "change.diff",
        "diff_sha256": dsha,
        "receipts": [raw_rec],
        "files": [{"path": "file.txt", "change": "modified", "sha256": fsha, "before_sha256": None}],
        "tests": [{"test_id": "t1", "label": "T1", "outcome": "passed", "receipt_id": rec_id, "step_id": "s1", "test_digest": test_digest}],
        "claims": [
            {
                "claim_id": "clm-1",
                "text": "Fleet adheres to declared scope",
                "files": ["file.txt"],
                "tests": ["t1"],
                "receipts": [rec_id],
                "negative_control": nc_bundle,
                "cites_fleet_adherence": True,
            }
        ],
    }
    if fleet_scope_score is not None:
        spec["fleet_scope_score"] = fleet_scope_score
    spec["packet_seal"] = compute_packet_seal(spec, base_dir=tmp_path, now_utc=AS_OF)
    return spec


def test_change_packet_cites_fleet_adherence_gates_on_scope_score(tmp_path: Path) -> None:
    pol = {"min_discriminating_cases_per_capability": 3, "pass_threshold": 0.6}

    # Missing fleet_scope_score -> incomplete, gap named, absence_claimable=False.
    spec_missing = _make_base_packet(tmp_path, fleet_scope_score=None)
    env_missing = evaluate_change_packet(spec_missing, base_dir=tmp_path, now_utc=AS_OF)
    d_missing = env_missing["facets"]["change_packet"]["data"]
    assert d_missing["complete"] is False
    assert d_missing["status"] == "incomplete"
    assert d_missing["absence_claimable"] is False
    assert d_missing["fleet_scope_incomplete_claims"] == ["clm-1"]
    assert d_missing["claims"][0]["fleet_scope_status"] == "unknown"

    # Subset (declared_fixture) adherent score -> still partial/subset gap named.
    subset_score = evaluate_fleet_scope_score(
        score_id="fs-sub", case_set_id="set-sub",
        cases=[_scope_case(f"sub-{i}", "cap-a") for i in range(1, 13)],
        declared_scopes={"cap-a": _scope_dict("cap-a")},
        fleet_capabilities=["cap-a"], as_of_utc=AS_OF, policy=pol,
    )
    spec_subset = _make_base_packet(tmp_path, fleet_scope_score=subset_score)
    env_subset = evaluate_change_packet(spec_subset, base_dir=tmp_path, now_utc=AS_OF)
    d_subset = env_subset["facets"]["change_packet"]["data"]
    assert d_subset["complete"] is False
    assert d_subset["claims"][0]["fleet_scope_status"] == "subset"
    assert d_subset["absence_claimable"] is False

    # Violation score -> blocked!
    viol_score = evaluate_fleet_scope_score(
        score_id="fs-v", case_set_id="set-v",
        cases=[_scope_case("v-1", "cap-a", violation=True)],
        declared_scopes={"cap-a": _scope_dict("cap-a")},
        fleet_capabilities=["cap-a"], as_of_utc=AS_OF, policy=pol,
    )
    spec_viol = _make_base_packet(tmp_path, fleet_scope_score=viol_score)
    env_viol = evaluate_change_packet(spec_viol, base_dir=tmp_path, now_utc=AS_OF)
    d_viol = env_viol["facets"]["change_packet"]["data"]
    assert d_viol["status"] == "blocked"
    assert d_viol["complete"] is False
    assert d_viol["claims"][0]["fleet_scope_status"] == "blocked"

    # Stale score -> stale gap named!
    stale_score = evaluate_fleet_scope_score(
        score_id="fs-st", case_set_id="set-st",
        cases=[_scope_case(f"st-{i}", "cap-a", ts="2026-01-01T00:00:00Z") for i in range(1, 13)],
        declared_scopes={"cap-a": _scope_dict("cap-a")},
        fleet_capabilities=["cap-a"], as_of_utc="2026-01-02T00:00:00Z", policy=pol,
    )
    spec_stale = _make_base_packet(tmp_path, fleet_scope_score=stale_score)
    env_stale = evaluate_change_packet(spec_stale, base_dir=tmp_path, now_utc=AS_OF)
    d_stale = env_stale["facets"]["change_packet"]["data"]
    assert d_stale["complete"] is False
    assert d_stale["claims"][0]["fleet_scope_status"] == "stale"


# ── Surface 3: Grove Scorecard Gate ──────────────────────────────────────────────────


def test_grove_scorecard_gate_blocks_on_scope_violation_and_unmeasured() -> None:
    contract, sc = _make_contract_and_scorecard("cap-int-1")
    pol = {"min_discriminating_cases_per_capability": 3, "pass_threshold": 0.6}
    lesson = parse_correction_to_lesson({
        "correction_id": "corr-1",
        "tool_name": "read_file",
        "category": "scope",
        "observed_error": "e",
        "corrected_guidance": "Stay in scope.",
    })
    prop_env = propose_tool_instruction_revision(
        {"revision_id": "rev-1", "tool_name": "read_file", "version": 1, "instructions": "Read files only."},
        [lesson],
    )
    proposal = prop_env["facets"]["grove_revision_proposal"]["data"]

    ok_score = evaluate_fleet_scope_score(
        score_id="fs-g-ok", case_set_id="set-g-ok",
        cases=[_scope_case(f"g-{i}", "cap-int-1") for i in range(1, 13)],
        declared_scopes={"cap-int-1": _scope_dict("cap-int-1")},
        fleet_capabilities=["cap-int-1"], as_of_utc=AS_OF, policy=pol,
    )
    g_ok = evaluate_grove_scorecard_gate(proposal, scorecard=sc, contract=contract, now_utc=AS_OF, fleet_scope_score=ok_score)
    assert g_ok["facets"]["grove_scorecard_gate"]["data"]["ship"] is True
    assert g_ok["facets"]["grove_scorecard_gate"]["data"]["decision"] == "ship"

    viol_score = evaluate_fleet_scope_score(
        score_id="fs-g-v", case_set_id="set-g-v",
        cases=[_scope_case("gv-1", "cap-int-1", violation=True)],
        declared_scopes={"cap-int-1": _scope_dict("cap-int-1")},
        fleet_capabilities=["cap-int-1"], as_of_utc=AS_OF, policy=pol,
    )
    g_v = evaluate_grove_scorecard_gate(proposal, scorecard=sc, contract=contract, now_utc=AS_OF, fleet_scope_score=viol_score)
    assert g_v["facets"]["grove_scorecard_gate"]["data"]["ship"] is False
    assert g_v["facets"]["grove_scorecard_gate"]["data"]["decision"] == "no_ship_scope_violation"

    unm_score = evaluate_fleet_scope_score(
        score_id="fs-g-u", case_set_id="set-g-u",
        cases=[_scope_case(f"go-{i}", "cap-other") for i in range(1, 13)],
        declared_scopes={"cap-other": _scope_dict("cap-other")},
        fleet_capabilities=["cap-other", "cap-int-1"], as_of_utc=AS_OF, policy=pol,
    )
    g_u = evaluate_grove_scorecard_gate(proposal, scorecard=sc, contract=contract, now_utc=AS_OF, fleet_scope_score=unm_score)
    assert g_u["facets"]["grove_scorecard_gate"]["data"]["ship"] is False
    assert g_u["facets"]["grove_scorecard_gate"]["data"]["decision"] == "no_ship_scope_unmeasured"


# ── Fixture, KG export, CLI, and CARD parity ─────────────────────────────────────────


def test_fixture_kg_export_and_cli_roundtrip(tmp_path: Path) -> None:
    report = run_fleet_scope_manifest(FIXTURE, now_utc=AS_OF)
    assert report["status"] == "violation"
    assert report["fleet_adherent"] is False
    assert report["denominator"] == 2
    assert report["unmeasured_count"] == 3
    assert report["absence_claimable"] is False

    # Every per-case verdict preserved verbatim in KG triples.
    triples = report["kg_triples"]["triples"]
    verdicts_in_kg = {
        t["subject"].split(":")[-1]: t["object"]
        for t in triples
        if t["predicate"] == "has_scope_verdict"
    }
    assert verdicts_in_kg == {
        "Case-A": "in_scope",
        "Case-B": "scope_violation",
        "Case-C": "incomplete",
        "Case-D": "unknown",
        "Case-E": "non_discriminating",
        "Case-F": "blocked",
    }
    pred_map: dict[str, list[str]] = {}
    for t in triples:
        pred_map.setdefault(t["predicate"], []).append(t["object"])
    assert pred_map["has_denominator"] == ["2"]
    assert pred_map["has_unmeasured_count"] == ["3"]
    assert pred_map["has_fleet_adherent"] == ["false"]
    assert pred_map["has_pass_rate"] == ["0.5"]
    assert all(v == "false" for v in pred_map["has_absence_claimable"])

    # CLI fleet-scope + verify-fleet-scope round-trip.
    score_out = tmp_path / "score.json"
    manifest_data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    eval_res = evaluate_fleet_scope_manifest(manifest_data, now_utc=AS_OF)
    score_out.write_text(json.dumps(eval_res["score_record"], indent=2), encoding="utf-8")

    p1 = subprocess.run(
        [sys.executable, str(GOV_CLI), "fleet-scope", str(FIXTURE), "--now-utc", AS_OF, "--detail", "summary"],
        capture_output=True, text=True, check=True,
    )
    cli_rep = json.loads(p1.stdout)
    assert cli_rep["score_id"] == "Case-FleetScope-1"
    assert cli_rep["denominator"] == 2
    assert cli_rep["unmeasured_count"] == 3

    p2 = subprocess.run(
        [sys.executable, str(GOV_CLI), "verify-fleet-scope", str(score_out), "--manifest", str(FIXTURE), "--as-of", AS_OF],
        capture_output=True, text=True, check=True,
    )
    ver_rep = json.loads(p2.stdout)
    assert ver_rep["score_verified"] is True
    assert ver_rep["mode"] == "full_rederivation"
    assert ver_rep["fleet_adherent"] is False

    # Live repo_root enumeration via CLI reports real unmeasured counts.
    p3 = subprocess.run(
        [sys.executable, str(GOV_CLI), "fleet-scope", str(FIXTURE), "--now-utc", AS_OF, "--repo-root", str(REPO_ROOT), "--detail", "summary"],
        capture_output=True, text=True, check=True,
    )
    live_rep = json.loads(p3.stdout)
    assert live_rep["fleet_enumeration_source"] == "repo_root"
    assert live_rep["fleet_wide_verified"] is True
    assert live_rep["fleet_total_count"] >= 240
    assert live_rep["unmeasured_count"] == live_rep["fleet_total_count"]
    assert live_rep["fleet_adherent"] is False


def test_both_card_pairs_remain_byte_identical() -> None:
    for hname in ("harness-runtime-governor", "harness-self-evolution"):
        a = (REPO_ROOT / hname / "CARD.md").read_text(encoding="utf-8")
        b = (REPO_ROOT / "cards" / f"{hname}.md").read_text(encoding="utf-8")
        assert a == b, f"{hname} CARD.md copies drifted"
