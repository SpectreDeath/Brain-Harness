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
