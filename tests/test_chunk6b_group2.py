"""Tests for chunk 6 §B group 2 (#23, #24, #25, #26, #28, #29)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent


def _add_path(rel: str) -> None:
    p = str(_ROOT / rel)
    if p not in sys.path:
        sys.path.insert(0, p)


def test_case_bundle_opinion_labels_assumed_fixed_u() -> None:
    _add_path("harness-osint/_tools")
    from osint_core.case_bundle import _append_case_record_triples

    rec = {
        "case_id": "case:demo",
        "status": "open",
        "entities": [{"kind": "domain", "value": "example.org", "confidence": 0.8}],
    }
    triples: list[dict[str, object]] = []
    _append_case_record_triples(rec, "case:demo", triples)
    opinions = [t["opinion"] for t in triples if isinstance(t, dict) and "opinion" in t]
    assert opinions, "Expected entity triple with opinion"
    for op in opinions:
        assert isinstance(op, dict)
        assert op["u"] == 0.40
        assert op["u_basis"] == "assumed_fixed"


def test_stylometry_rolling_delta_detects_distance_spike_and_surfaces_limitations() -> None:
    _add_path("harness-stylometry-forensics/_tools")
    from stylo_core.pipeline import AnalysisRequest, run_stylo_analysis
    from stylo_core.stylometry import analyze_rolling_delta

    vocab_a = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot"]
    vocab_x = ["zephyr", "quartz", "nebula", "fjord", "glyph", "prism"]
    text = " ".join(vocab_a * 8 + vocab_x * 8)
    cands = {
        "author_a": [" ".join(vocab_a * 12)],
        "author_b": [" ".join(["omega", "sigma", "theta", "kappa", "lambda", "zeta"] * 12)],
    }
    env = analyze_rolling_delta(text, cands, window_size=40, step=40, source_label="spike_probe")
    data = env["facets"]["stylometry"]["data"]
    assert data["window_count"] >= 2
    assert data["shift_detected"] is True
    assert any("distance_spike" in ev["reason"] for ev in data["shift_events"])

    req = AnalysisRequest(
        target_text=text,
        target_label="spike_probe",
        candidates=cands,
        rolling_window_size=40,
        rolling_step=40,
    )
    res = run_stylo_analysis(req)
    summary = res.get("stylometry_summary") or res.get("summary") or {}
    if not summary:
        # Check nested pipeline_report payload
        for v in res.values():
            if isinstance(v, dict) and "limitations" in v:
                summary = v
                break
    assert "limitations" in summary and isinstance(summary["limitations"], list) and summary["limitations"]


def test_kg_fusion_labels_corroboration_basis_honestly() -> None:
    _add_path("harness-knowledge-graph/_tools")
    from kg_core.graph_fusion import fuse_triple_envelopes

    env1 = {
        "schema": "kg_triples/1",
        "facets": {
            "normalized_triples": {
                "data": {
                    "source_schema": "schema_a",
                    "triples": [{"subject": "a", "predicate": "rel", "object": "b", "provenance": "ev:invented-1"}],
                }
            }
        },
    }
    env2 = {
        "schema": "kg_triples/1",
        "facets": {
            "normalized_triples": {
                "data": {
                    "source_schema": "schema_b",
                    "triples": [{"subject": "a", "predicate": "rel", "object": "b", "provenance": "ev:invented-2"}],
                }
            }
        },
    }
    env = fuse_triple_envelopes([env1, env2], source_label="fusion_probe")
    fdata = env["facets"]["fused_graph"]["data"]
    assert fdata["total_triples"] == 1
    assert fdata["corroborated_count"] == 1
    assert fdata["corroboration_basis"] == "asserted_provenance_consistency_only"


def test_ont_query_bogus_start_node_fails_closed() -> None:
    _add_path("harness-ontology-spider/_tools")
    from ont_core.dialog_reasoner import run_dialog_queries

    facts = [{"subject": "a", "predicate": "links", "object": "b", "provenance": "ev:1"}]
    res = run_dialog_queries(facts, start_node="nonexistent_node_xyz", source_label="ont_probe")
    facet = res["facets"]["dialog_reasoning"]
    data = facet["data"]
    assert data["status"] == "error"
    assert data["error"] == "unknown_start_node"
    assert data["reachable_count"] == 0
    assert facet["coverage"]["status"] == "partial"


def test_no_placeholder_execute_cli_step_rows_in_cards() -> None:
    leftovers = []
    for p in sorted(_ROOT.glob("harness-*/CARD.md")):
        cnt = p.read_text(encoding="utf-8", errors="ignore").count("Execute CLI step.")
        if cnt:
            leftovers.append((p.parent.name, cnt))
    assert not leftovers, f"Placeholder 'Execute CLI step.' rows remain: {leftovers}"


def test_thin_harnesses_cli_pipeline_behaviour() -> None:
    import subprocess

    for hname, cli_rel, manifest_rel in (
        (
            "harness-literature-media-forge",
            ".agents/skills/book-to-skill-forge/scripts/lit_cli.py",
            "fixtures/lit_manifest.json",
        ),
        (
            "harness-repo-plugin-forge",
            ".agents/skills/external-repo-bridge-forge/scripts/rpf_cli.py",
            "fixtures/rpf_manifest.json",
        ),
    ):
        hdir = _ROOT / hname
        proc = subprocess.run(
            [sys.executable, str(hdir / cli_rel), "run-pipeline", str(hdir / manifest_rel)],
            cwd=hdir,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert proc.returncode == 0, f"{hname} run-pipeline failed: {proc.stderr}"
        payload = json.loads(proc.stdout)
        assert isinstance(payload, dict) and payload.get("schema")
