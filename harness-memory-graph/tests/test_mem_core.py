"""Tests for pure-stdlib _tools/mem_core and mem_cli.py."""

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

from mem_core import (
    TargetFailure,
    curate_dead_end_traps,
    deduplicate_entities_minhash,
    evaluate_ebbinghaus_decay,
    inspect_mem_bundle,
    rank_okf_bm25,
    run_mem_pipeline,
)


def test_ebbinghaus_minhash_and_okf_bm25() -> None:
    dec = evaluate_ebbinghaus_decay([
        {"memory_id": "fast_decay", "elapsed_turns": 20, "retrieval_count": 0, "base_stability": 1.0},
        {"memory_id": "contested", "elapsed_turns": 1, "contradicted": True},
    ])
    items = {x["memory_id"]: x for x in dec["facets"]["ebbinghaus_retention"]["data"]["items"]}
    assert items["fast_decay"]["next_state"] == "DECAYED"
    assert items["contested"]["next_state"] == "CONTESTED"

    ded = deduplicate_entities_minhash([
        {"id": "1", "name": "Alpha Beta Gamma Corp"},
        {"id": "2", "name": "Alpha Beta Gamma Corp."},
        {"id": "noise", "name": "xxxx"},
    ], jaccard_threshold=0.5)
    dd = ded["facets"]["minhash_dedup"]["data"]
    assert dd["low_entropy_dropped"] == ["noise"]
    assert dd["duplicate_pair_count"] == 1
    assert dd["duplicates"][0]["canonical_name"] == "Alpha Beta Gamma Corp"

    bm = rank_okf_bm25([
        {"doc_id": "d1", "title": "Bitemporal Graph", "text": "retention decay"},
        {"doc_id": "d2", "title": "Cooking", "text": "pasta sauce"},
    ], query="retention decay")
    assert bm["facets"]["okf_bm25"]["data"]["top_doc_id"] == "d1"


def test_bundle_tamper_and_pipeline_cli() -> None:
    report = run_mem_pipeline(HARNESS_ROOT / "fixtures" / "mem_manifest.json")
    assert report["case_id"] == "MEM-DEMO-001"
    assert report["decay_summary"]["decayed_count"] == 1
    assert report["dedup_summary"]["duplicate_pair_count"] == 1
    assert report["bm25_summary"]["top_doc_id"] == "okf-1"
    assert report["kg_triples"]["schema"] == "mem_core.kg_triples/1"

    info = inspect_mem_bundle(report["bundle"], verify=True)
    assert info["envelope_count"] == 3

    report["bundle"]["envelopes"][0]["artifact"]["path"] = "tampered"
    with pytest.raises(TargetFailure):
        inspect_mem_bundle(report["bundle"], verify=True)

    cli = HARNESS_ROOT / ".agents" / "skills" / "ebbinghaus-memory-governor" / "scripts" / "mem_cli.py"
    proc = subprocess.run(
        [sys.executable, str(cli), "run-pipeline", str(HARNESS_ROOT / "fixtures" / "mem_manifest.json"), "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["case_id"] == "MEM-DEMO-001"


def test_memory_subcommands_and_threshold_edges(tmp_path: Path) -> None:
    cli = HARNESS_ROOT / ".agents" / "skills" / "ebbinghaus-memory-governor" / "scripts" / "mem_cli.py"

    mems_p = tmp_path / "memories.json"
    mems_p.write_text(
        json.dumps([
            {"memory_id": "fresh", "elapsed_turns": 0, "retrieval_count": 5, "base_stability": 10.0},
            {"memory_id": "stale", "elapsed_turns": 50, "retrieval_count": 0, "base_stability": 1.0},
        ]),
        encoding="utf-8",
    )
    dec_proc = subprocess.run(
        [sys.executable, str(cli), "eval-decay", str(mems_p), "--floor", "0.5"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert dec_proc.returncode == 0, dec_proc.stderr
    dec_items = {x["memory_id"]: x for x in json.loads(dec_proc.stdout)["facets"]["ebbinghaus_retention"]["data"]["items"]}
    assert dec_items["fresh"]["retention"] > dec_items["stale"]["retention"]
    assert dec_items["stale"]["next_state"] == "DECAYED"

    ents_p = tmp_path / "entities.json"
    ents_p.write_text(
        json.dumps([
            {"id": "e1", "name": "Palantir Technologies Inc"},
            {"id": "e2", "name": "Palantir Technologies Inc."},
            {"id": "low", "name": "zzzz"},
        ]),
        encoding="utf-8",
    )
    ded_proc = subprocess.run(
        [sys.executable, str(cli), "dedup-entities", str(ents_p)],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert ded_proc.returncode == 0, ded_proc.stderr
    assert json.loads(ded_proc.stdout)["facets"]["minhash_dedup"]["data"]["duplicate_pair_count"] == 1

    corpus_p = tmp_path / "corpus.json"
    corpus_p.write_text(
        json.dumps([
            {"doc_id": "d1", "title": "SHACL Validation", "text": "formal ontology policy rules"},
            {"doc_id": "d2", "title": "Weather Notes", "text": "sunny skies tomorrow"},
        ]),
        encoding="utf-8",
    )
    okf_proc = subprocess.run(
        [sys.executable, str(cli), "rank-okf", str(corpus_p), "--query", "ontology shacl"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert okf_proc.returncode == 0, okf_proc.stderr
    assert json.loads(okf_proc.stdout)["facets"]["okf_bm25"]["data"]["top_doc_id"] == "d1"


def test_dead_end_traps_ledger_cap_consolidation_and_cli(tmp_path: Path) -> None:
    existing = [
        {"mechanism_tag": "side_streams", "base_sha": "sha1", "measured_delta": -0.02, "kill_bar": 0.01, "reason_died": "launch overhead"},
        {"mechanism_tag": "l2_prefetch", "base_sha": "sha1", "measured_delta": -0.01, "kill_bar": 0.01, "reason_died": "cache thrash"},
    ]
    new_outcomes = [
        {"lever": "side_streams", "base_sha": "sha2", "measured_delta": -0.03, "kill_bar": 0.01, "reason_died": "stream sync penalty", "status": "KILLED"},
        {"lever": "l2_prefetch", "status": "KEPT"},
        {"lever": "router_fusion", "base_sha": "sha2", "measured_delta": -0.005, "kill_bar": 0.02, "reason_died": "register pressure"},
    ]
    env = curate_dead_end_traps(existing, new_outcomes, max_entries=2)
    ldata = env["facets"]["dead_end_traps_ledger"]["data"]
    assert ldata["active_count"] == 2
    assert ldata["retired_kept"] == ["l2_prefetch"]
    by_tag = {t["mechanism_tag"]: t for t in ldata["traps"]}
    assert by_tag["side_streams"]["occurrences"] == 2
    assert by_tag["side_streams"]["bases_tested"] == ["sha1", "sha2"]
    assert "router_fusion" in by_tag

    # Enforce hard cap eviction when > max_entries
    cap_env = curate_dead_end_traps(
        existing + [{"mechanism_tag": "extra_1", "reason_died": "slow"}, {"mechanism_tag": "extra_2", "reason_died": "slow"}],
        [],
        max_entries=2,
    )
    cdata = cap_env["facets"]["dead_end_traps_ledger"]["data"]
    assert cdata["active_count"] == 2
    assert cdata["evicted_count"] == 2

    cli = HARNESS_ROOT / ".agents" / "skills" / "ebbinghaus-memory-governor" / "scripts" / "mem_cli.py"
    traps_p = tmp_path / "traps.json"
    traps_p.write_text(json.dumps({"existing_traps": existing, "new_outcomes": new_outcomes, "max_entries": 30}), encoding="utf-8")
    proc = subprocess.run([sys.executable, str(cli), "curate-traps", str(traps_p)], cwd=str(HARNESS_ROOT), capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["facets"]["dead_end_traps_ledger"]["data"]["active_count"] == 2
