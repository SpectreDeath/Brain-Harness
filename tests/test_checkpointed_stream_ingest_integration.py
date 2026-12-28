"""Integration tests for Medallion #8 checkpointed stream ingest across portal_hub, model_gateway, policy_compile, CLI, KG recipe, and derived counts."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_PORTAL_TOOLS = _REPO_ROOT / "harness-portal-hub" / "_tools"
for _p in (_REPO_ROOT, _PORTAL_TOOLS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from _compose import checkpointed_stream_ingest as csi  # noqa: E402
from _compose.checkpointed_stream_ingest_synth import make_stream_ingest_manifest  # noqa: E402
from portal_core.checkpointed_stream_ingest import (  # noqa: E402
    evaluate_stream_ingest_manifest,
    run_stream_ingest_manifest,
)

FIXTURE = _REPO_ROOT / "harness-portal-hub" / "fixtures" / "checkpointed_stream_ingest_manifest.json"
RECIPE = _REPO_ROOT / "recipes" / "checkpointed_stream_ingest_kg_chain.json"
CLI_SCRIPT = (
    _REPO_ROOT
    / "harness-portal-hub"
    / ".agents"
    / "skills"
    / "agora-mcp-workbench-architect"
    / "scripts"
    / "portal_cli.py"
)


def test_fixture_matches_synth_and_all_verdicts_honest() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    synth = make_stream_ingest_manifest()
    assert on_disk == synth

    evaluated = evaluate_stream_ingest_manifest(on_disk)
    assert evaluated["case_count"] == 8
    assert evaluated["offline_records_only"] is True
    assert evaluated["live_connectors_executed"] is False
    assert evaluated["absence_claimable"] is False
    assert evaluated["wired_surfaces"] == ["portal_hub", "model_gateway", "policy_compile"]
    assert evaluated["unwired_surfaces_status"] == {s: "unknown" for s in csi.DE_SCOPED_SURFACES}

    by_id = {c["run_id"]: c for c in evaluated["cases"]}
    assert by_id["run-a-verified-exactly-once"]["verdict"] == "exactly_once_verified"
    assert by_id["run-a-verified-exactly-once"]["claim_blocked"] is False
    assert by_id["run-a-verified-exactly-once"]["derived_delivery_guarantee"] == "exactly_once"

    assert by_id["run-b-partial-offset-gap"]["verdict"] == "at_least_once_partial"
    assert by_id["run-b-partial-offset-gap"]["claim_blocked"] is True
    assert by_id["run-b-partial-offset-gap"]["denominator"]["gap_count"] == 5

    assert by_id["run-c-partial-duplicate-delivery"]["verdict"] == "at_least_once_partial"
    assert by_id["run-c-partial-duplicate-delivery"]["claim_blocked"] is True
    assert by_id["run-c-partial-duplicate-delivery"]["denominator"]["duplicate_count"] == 5

    assert by_id["run-d-unknown-expired-offset-on-resume"]["verdict"] == "unknown_incomplete"
    assert by_id["run-d-unknown-expired-offset-on-resume"]["claim_blocked"] is True
    assert by_id["run-d-unknown-expired-offset-on-resume"]["denominator"]["expired_offset_count"] == 5

    assert by_id["run-e-blocked-checkpoint-regression-replay"]["verdict"] == "blocked_ingest_violation"
    assert by_id["run-e-blocked-checkpoint-regression-replay"]["replay_detected"] is True
    assert "checkpoint_regression_replay_refused" in by_id["run-e-blocked-checkpoint-regression-replay"]["refusals"]

    assert by_id["run-f-blocked-checkpoint-ahead-of-sink"]["verdict"] == "blocked_ingest_violation"
    assert "checkpoint_ahead_of_sink_refused" in by_id["run-f-blocked-checkpoint-ahead-of-sink"]["refusals"]

    assert by_id["run-g-blocked-label-only-idempotency"]["verdict"] == "blocked_ingest_violation"
    assert "label_only_idempotency_refused" in by_id["run-g-blocked-label-only-idempotency"]["refusals"]

    assert by_id["run-h-blocked-unbounded-trigger-labelled-bounded"]["verdict"] == "blocked_ingest_violation"
    assert "unbounded_trigger_labelled_bounded_refused" in by_id["run-h-blocked-unbounded-trigger-labelled-bounded"]["refusals"]

    actual_counts: dict[str, int] = {}
    for c in evaluated["cases"]:
        actual_counts[c["verdict"]] = actual_counts.get(c["verdict"], 0) + 1
    assert evaluated["verdict_counts"] == actual_counts

    kg = evaluated["kg_triples"]
    assert kg["triple_count"] == len(kg["triples"])
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    triples = {(t["subject"], t["predicate"], t["object"]) for t in kg["triples"]}
    assert ("checkpointed_stream_ingest:run-a-verified-exactly-once", "csi_verdict", "exactly_once_verified") in triples
    assert ("checkpointed_stream_ingest:run-b-partial-offset-gap", "csi_gap_count", "5") in triples
    assert ("checkpointed_stream_ingest:run-c-partial-duplicate-delivery", "csi_duplicate_count", "5") in triples
    assert ("checkpointed_stream_ingest:run-e-blocked-checkpoint-regression-replay", "csi_replay_detected", "true") in triples
    assert ("checkpointed_stream_ingest:run-f-blocked-checkpoint-ahead-of-sink", "csi_absence_claimable", "false") in triples


def test_wired_surfaces_and_descoped_surface_rejection() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    evaluated = evaluate_stream_ingest_manifest(on_disk)
    by_id = {c["run_id"]: c for c in evaluated["cases"]}

    assert by_id["run-a-verified-exactly-once"]["surfaces"]["portal_hub"]["ingest_exactly_once_usable"] is True
    assert by_id["run-e-blocked-checkpoint-regression-replay"]["surfaces"]["portal_hub"]["replay_quarantined"] is True
    assert by_id["run-a-verified-exactly-once"]["surfaces"]["model_gateway"]["safe_to_claim_exactly_once"] is True
    assert by_id["run-b-partial-offset-gap"]["surfaces"]["model_gateway"]["safe_to_claim_exactly_once"] is False
    assert by_id["run-b-partial-offset-gap"]["surfaces"]["model_gateway"]["must_disclose_partial_or_replay"] is True
    assert by_id["run-b-partial-offset-gap"]["surfaces"]["policy_compile"]["gap_count"] == 5
    assert by_id["run-c-partial-duplicate-delivery"]["surfaces"]["policy_compile"]["duplicate_count"] == 5
    assert by_id["run-d-unknown-expired-offset-on-resume"]["surfaces"]["policy_compile"]["expired_offset_count"] == 5
    assert by_id["run-e-blocked-checkpoint-regression-replay"]["surfaces"]["policy_compile"]["regression_count"] >= 1
    assert by_id["run-f-blocked-checkpoint-ahead-of-sink"]["surfaces"]["policy_compile"]["checkpoint_ahead_count"] >= 1

    bad = copy.deepcopy(on_disk)
    bad["cases"][0]["surface"] = "live_kafka_stream_consumer"
    with pytest.raises(csi.StreamIngestFailure, match="unsupported_surface"):
        evaluate_stream_ingest_manifest(bad)

    bad_key = copy.deepcopy(on_disk)
    bad_key["trust_all"] = True
    with pytest.raises(csi.StreamIngestFailure, match="unknown_key"):
        evaluate_stream_ingest_manifest(bad_key)


def test_cli_summary_complete_and_failure_exit_code(tmp_path: Path) -> None:
    proc_sum = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "checkpointed-stream-ingest", str(FIXTURE), "--detail", "summary"],
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc_sum.stdout)
    assert out["case_id"] == "Case-CheckpointedStreamIngest-1"
    assert out["case_count"] == 8
    assert out["absence_claimable"] is False
    assert out["live_connectors_executed"] is False
    assert "kg_triples" not in out

    rep_full = run_stream_ingest_manifest(FIXTURE, detail="complete")
    assert rep_full["bundle_id"].startswith("portalb:")
    assert rep_full["kg_triples"]["triple_count"] == len(rep_full["kg_triples"]["triples"])

    bad_path = tmp_path / "bad_manifest.json"
    bad_manifest = json.loads(FIXTURE.read_text(encoding="utf-8"))
    bad_manifest["cases"][0]["policy"] = {"allow_offset_gap": True}
    bad_path.write_text(json.dumps(bad_manifest), encoding="utf-8")
    proc_bad = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "checkpointed-stream-ingest", str(bad_path), "--detail", "summary"],
        capture_output=True,
        text=True,
    )
    assert proc_bad.returncode == 2
    err = json.loads(proc_bad.stderr)
    assert err["failure_kind"] == "policy_floor_violation"


def test_recipe_validation_connection_binding_counts_and_card_parity() -> None:
    proc = subprocess.run(
        [sys.executable, str(_REPO_ROOT / "_compose" / "compose_cli.py"), "validate-recipe", str(RECIPE)],
        capture_output=True,
        text=True,
        check=True,
    )
    val = json.loads(proc.stdout)
    assert val["valid"] is True
    assert val["recipe_id"] == "checkpointed_stream_ingest_kg_chain"
    assert val["effects_audit"]["strict"] is True

    conns = json.loads((_REPO_ROOT / "connections.json").read_text(encoding="utf-8"))
    assert conns["connection_count"] == len(conns["connections"])
    assert conns["root_count"] == 0
    entry = next(c for c in conns["connections"] if c["ref"] == "conn:portal-hub-checkpointed-stream-ingest-manifest-json")
    actual_sha = hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
    assert entry["expected_sha256"] == actual_sha

    rec_count = len(list((_REPO_ROOT / "recipes").glob("*.json")))
    arch_txt = (_REPO_ROOT / "_compose" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert f"`{rec_count}` multi-harness recipes" in arch_txt
    assert f"across all `{rec_count}` recipes" in arch_txt
    assert f"`{conns['connection_count']}` `connections.json` bindings" in arch_txt

    c1 = (_REPO_ROOT / "harness-portal-hub" / "CARD.md").read_bytes()
    c2 = (_REPO_ROOT / "cards" / "harness-portal-hub.md").read_bytes()
    assert c1 == c2
    for name in csi.DE_SCOPED_SURFACES:
        assert name.encode("utf-8") in c1
