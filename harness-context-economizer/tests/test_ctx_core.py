"""Tests for pure-stdlib _tools/ctx_core and ctx_cli.py."""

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

from ctx_core import (
    ContentAddressedTrace,
    TargetFailure,
    adopt_transcript_edit,
    assert_trace_outside_workspace,
    audit_context_budgets,
    commit_transcript_accepted,
    compress_tool_observation,
    inspect_ctx_bundle,
    plan_overflow_compaction,
    rank_repomap_symbols,
    reconstruct_request,
    rollback_transcript_to_last_good,
    run_ctx_pipeline,
)


def test_budget_audit_smart_crusher_and_repomap(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("# Clean\n- [Doc](README.md)\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# Readme\n", encoding="utf-8")
    clean_ba = audit_context_budgets(tmp_path)
    assert clean_ba["facets"]["context_budget_audit"]["data"]["compliant"] is True

    ba = audit_context_budgets(HARNESS_ROOT)
    d = ba["facets"]["context_budget_audit"]["data"]
    assert d["agents_lines"] <= 80
    assert d["skill_count"] == 6

    raw = "\n".join(["repeat"] * 25 + ["tail"])
    comp = compress_tool_observation(raw, max_lines=6)
    cd = comp["facets"]["headroom_compression"]["data"]
    assert cd["compressed_lines"] < cd["raw_lines"]
    assert cd["savings_percent"] > 50.0

    rm = rank_repomap_symbols({"a.py": "def fn():\n    pass\n", "b.py": "from a import fn\nfn()\n"}, token_budget=50)
    assert rm["facets"]["repomap_packing"]["data"]["packed"][0]["path"] == "a.py"


def test_bundle_tamper_and_pipeline_cli() -> None:
    report = run_ctx_pipeline(HARNESS_ROOT / "fixtures" / "ctx_manifest.json")
    assert report["case_id"] == "CTX-DEMO-001"
    assert report["crusher_summary"]["savings_percent"] > 0.0
    assert report["kg_triples"]["schema"] == "ctx_core.kg_triples/1"

    info = inspect_ctx_bundle(report["bundle"], verify=True)
    assert info["envelope_count"] == 3

    report["bundle"]["envelopes"][0]["artifact"]["path"] = "tampered"
    with pytest.raises(TargetFailure):
        inspect_ctx_bundle(report["bundle"], verify=True)

    cli = HARNESS_ROOT / ".agents" / "skills" / "token-economizer" / "scripts" / "ctx_cli.py"
    proc = subprocess.run(
        [sys.executable, str(cli), "run-pipeline", str(HARNESS_ROOT / "fixtures" / "ctx_manifest.json"), "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["case_id"] == "CTX-DEMO-001"


def test_calltrace_prefix_delta_transcript_rollback_and_compaction(tmp_path: Path) -> None:
    session_dir = tmp_path / "sessions" / "s1"
    session_dir.mkdir(parents=True)

    # Trace inside session_dir must be rejected
    with pytest.raises(TargetFailure):
        assert_trace_outside_workspace(session_dir / "trace", session_dir)

    trace = ContentAddressedTrace(tmp_path / "trace" / "s1", workspace_dir=session_dir)
    items_1 = [{"role": "user", "content": [{"type": "input_text", "text": "hello"}]}]
    r1 = trace.record_request({"model": "m1", "input": items_1}, turn=1)
    assert r1["keep"] == 0 and len(r1["add"]) == 1

    items_2 = items_1 + [{"role": "assistant", "content": [{"type": "output_text", "text": "world"}]}]
    r2 = trace.record_request({"model": "m1", "input": items_2}, turn=2, cache_points=[1])
    assert r2["keep"] == 1 and len(r2["add"]) == 1
    rebuilt = reconstruct_request(trace.dir, 2)
    assert rebuilt["verified"] is True
    assert rebuilt["request"]["input"][1]["content"][0]["cache_control"] == {"type": "ephemeral"}

    # Commit good transcript, self-edit mid-turn keeping tail, then rollback on crash/rejection
    committed = commit_transcript_accepted(session_dir, items_1)
    edited_disk = [{"role": "user", "content": [{"type": "input_text", "text": "pruned"}]}]
    (session_dir / "transcript.json").write_text(json.dumps({"items": edited_disk}), encoding="utf-8")

    in_mem = items_1 + [{"role": "assistant", "content": [{"type": "output_text", "text": "in_flight_tail"}]}]
    adopted = adopt_transcript_edit(
        session_dir,
        in_memory_items=in_mem,
        saved_len=1,
        saved_sha=committed["sha"],
        turn=2,
        trace=trace,
    )
    assert adopted["valid"] is True
    assert adopted["edited_pending"] is True
    assert adopted["tail_preserved"] == 1
    assert len(adopted["items"]) == 2

    rolled = rollback_transcript_to_last_good(session_dir)
    assert rolled["rolled_back"] is True
    assert rolled["items"] == items_1

    # Overflow-only compaction: model self-manages below limit, compacts on overflow
    self_mgr = plan_overflow_compaction(items_2, context_window=128000, auto_compact=False)
    assert self_mgr["facets"]["overflow_compaction"]["data"]["action"] == "MODEL_SELF_MANAGE"

    overflow = plan_overflow_compaction(
        [{"role": "user", "content": "x " * 100} for _ in range(10)],
        context_window=200,
        reserve_tokens=50,
        keep_recent_tokens=40,
        overflow_error=True,
    )["facets"]["overflow_compaction"]["data"]
    assert overflow["action"] == "OVERFLOW_FALLBACK_COMPACT"
    assert overflow["split_index"] >= 1
