"""Standalone tests for pure-stdlib `_tools/stylo_core` and `stylo_cli.py`."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import sys

from click.testing import CliRunner

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_DIR = HARNESS_ROOT / ".agents" / "skills" / "stylometric-authorship-forensics" / "scripts"
for p in (TOOLS_DIR, CLI_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import stylo_cli  # noqa: E402
from stylo_core import (  # noqa: E402
    AnalysisRequest,
    Budgets,
    TargetFailure,
    TextDocument,
    analyze_rolling_delta,
    audit_rhetoric_and_logic,
    audit_veracity,
    build_corpus_profiles,
    calculate_zeta_scores,
    compare_authors,
    export_knowledge_graph_triples,
    extract_linguistic_fingerprint,
    ingest_records_payload,
    inspect_stylo_bundle,
    mendenhall_word_length_distribution,
    normalize_corpora,
    run_stylo_analysis,
    run_stylo_pipeline,
    scan_watermarks,
    verify_impostors,
)


def test_stylo_core_pure_stdlib_ast() -> None:
    forbidden = {"harness", "nltk", "spacy", "numpy", "scipy", "textblob", "requests", "httpx"}
    for py in sorted((TOOLS_DIR / "stylo_core").glob("*.py")):
        tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and node.type is None:
                raise AssertionError(f"Bare except in {py.name}")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden
            if isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden


def test_fingerprint_stylometry_rolling_delta_and_impostors() -> None:
    fixtures = HARNESS_ROOT / "fixtures"
    suspect = (fixtures / "sample_suspect.txt").read_text(encoding="utf-8")
    candidates = json.loads((fixtures / "candidates.json").read_text(encoding="utf-8"))
    impostors = json.loads((fixtures / "impostors.json").read_text(encoding="utf-8"))

    fp_env = extract_linguistic_fingerprint(suspect, author_id="unknown", source_label="sample_suspect.txt")
    fp_data = fp_env["facets"]["fingerprint"]["data"]
    assert fp_env["evidence_id"].startswith("ev:")
    assert fp_data["token_count"] > 80
    assert fp_data["punctuation_per_1k"]["em_dash"] > 0
    assert sum(mendenhall_word_length_distribution(suspect).values()) > 0.99

    cmp_env = compare_authors(suspect, candidates)
    cmp_data = cmp_env["facets"]["stylometry"]["data"]
    assert cmp_data["top_candidate"] == "author_mercer"
    assert cmp_data["zeta_contrast"]["vocab_evaluated"] > 0

    zeta = calculate_zeta_scores(candidates["author_mercer"], candidates["author_vance"], min_freq=1, top_n=5)
    assert zeta["preferred_a"] and zeta["preferred_b"]

    # Rolling delta detects shift when mixing Mercer + Vance prose
    mixed = candidates["author_mercer"][0] + " " + candidates["author_vance"][0] + " " + candidates["author_vance"][1]
    rd_env = analyze_rolling_delta(mixed, candidates, window_size=20, step=10)
    rd_data = rd_env["facets"]["stylometry"]["data"]
    assert rd_data["window_count"] >= 3
    assert rd_data["shift_detected"] is True

    # Deterministic seeded impostors verification
    imp1 = verify_impostors(suspect, "author_mercer", candidates["author_mercer"], impostors, iterations=40, mfw_size=25, seed=7)
    imp2 = verify_impostors(suspect, "author_mercer", candidates["author_mercer"], impostors, iterations=40, mfw_size=25, seed=7)
    assert imp1["facets"]["stylometry"]["data"]["confidence"] == imp2["facets"]["stylometry"]["data"]["confidence"]
    assert imp1["facets"]["stylometry"]["data"]["verified"] is True

    # Empty corpus refuses cleanly
    try:
        verify_impostors(suspect, "author_mercer", [], impostors)
        raise AssertionError("Expected TargetFailure on empty suspect corpus")
    except TargetFailure as exc:
        assert exc.failure_kind == "selection"


def test_watermarks_veracity_rhetoric_and_records_ingest() -> None:
    fixtures = HARNESS_ROOT / "fixtures"
    wm_text = (fixtures / "sample_watermarked.txt").read_text(encoding="utf-8")
    suspect = (fixtures / "sample_suspect.txt").read_text(encoding="utf-8")
    vault = json.loads((fixtures / "vault_samples.json").read_text(encoding="utf-8"))
    sigs = json.loads((fixtures / "signatures.json").read_text(encoding="utf-8"))

    wm_env = scan_watermarks(wm_text, source_label="sample_watermarked.txt")
    wm_data = wm_env["facets"]["watermarks"]["data"]
    assert wm_data["has_invisible_markers"] is True
    assert wm_data["invisible_marker_count"] == 2
    assert wm_data["detected_markers"][0]["codepoint"] == "U+200B"
    assert wm_data["status"] == "WATERMARK_SIGNALS_DETECTED"

    ver_env = audit_veracity(suspect, vault_texts=vault, signatures_doc=sigs)
    ver_data = ver_env["facets"]["veracity"]["data"]
    assert 0.0 <= ver_data["trust_score"]["nts"] <= 100.0
    assert ver_data["model_origin"]["detected_family"] == "ARCHIVAL_CLERK"

    # Rhetoric & contradiction detection
    contradictory = (
        "In all candor, the audit was completed on time. "
        "To be perfectly honest, the audit was not started yet. "
        "Honestly, the results will increase output while the final results will decrease output."
    )
    rl_env = audit_rhetoric_and_logic(contradictory, budgets=Budgets())
    rl_data = rl_env["facets"]["rhetoric_logic"]["data"]
    assert rl_data["emphatic_qualifiers_count"] >= 2
    assert rl_data["contradiction_count"] >= 1

    # records/1 ingestion
    rec_doc = json.loads((fixtures / "sample_records.json").read_text(encoding="utf-8"))
    combined, rec_env = ingest_records_payload(rec_doc, source_label="fixtures/sample_records.json")
    assert "municipal ledger" in combined
    assert rec_env["facets"]["records_ingest"]["data"]["record_count"] == 2


def test_pipeline_bundle_tamper_and_cli_roundtrip(tmp_path: Path) -> None:
    report = run_stylo_pipeline(HARNESS_ROOT / "fixtures" / "stylo_manifest.json")
    assert report["schema"] == "stylo_core.pipeline_report/1"
    assert report["case_id"] == "STYLO-DEMO-001"
    assert report["stylometry_summary"]["top_candidate"] == "author_mercer"
    assert report["watermark_summary"]["invisible_marker_count"] == 2
    assert inspect_stylo_bundle(report["bundle"], verify=True)["envelope_count"] == 7

    # Tamper detection rejects modified bundle
    tampered = json.loads(json.dumps(report["bundle"]))
    tampered["case_id"] = "TAMPERED"
    try:
        inspect_stylo_bundle(tampered, verify=True)
        raise AssertionError("Expected TargetFailure('integrity') on tampered bundle")
    except TargetFailure as exc:
        assert exc.failure_kind == "integrity"

    runner = CliRunner()
    out_file = tmp_path / "stylo_report.json"
    res = runner.invoke(
        stylo_cli.cli,
        ["run-pipeline", str(HARNESS_ROOT / "fixtures" / "stylo_manifest.json"), "--detail", "complete", "-o", str(out_file)],
    )
    assert res.exit_code == 0, res.output
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["bundle"]["bundle_id"].startswith("stylob:")

    bundle_file = tmp_path / "bundle.json"
    bundle_file.write_text(json.dumps(payload["bundle"]), encoding="utf-8")
    kg_res = runner.invoke(stylo_cli.cli, ["kg-export", str(bundle_file)])
    assert kg_res.exit_code == 0, kg_res.output
    kg_doc = json.loads(kg_res.output)
    assert kg_doc["schema"] == "stylo_core.kg_triples/1"
    assert kg_doc["triple_count"] >= 6
    assert export_knowledge_graph_triples(payload["bundle"])["triple_count"] == kg_doc["triple_count"]

    rec_res = runner.invoke(stylo_cli.cli, ["ingest-records", str(HARNESS_ROOT / "fixtures" / "sample_records.json")])
    assert rec_res.exit_code == 0, rec_res.output
    assert json.loads(rec_res.output)["evidence_id"].startswith("ev:")

    rec_full = runner.invoke(
        stylo_cli.cli,
        ["ingest-records", str(HARNESS_ROOT / "fixtures" / "sample_records.json"), "--full-report"],
    )
    assert rec_full.exit_code == 0, rec_full.output
    rec_report = json.loads(rec_full.output)
    assert rec_report["schema"] == "stylo_core.pipeline_report/1"
    preds = {t["predicate"] for t in rec_report["kg_triples"]["triples"]}
    assert "records_ingested_count" in preds


def test_deep_seams_document_corpus_and_analyze_json() -> None:
    fixtures = HARNESS_ROOT / "fixtures"
    suspect = (fixtures / "sample_suspect.txt").read_text(encoding="utf-8")
    candidates = json.loads((fixtures / "candidates.json").read_text(encoding="utf-8"))

    doc = TextDocument.from_text(suspect)
    assert doc.size_bytes == len(suspect.encode("utf-8"))
    assert len(doc.tokens) > 80

    norm = normalize_corpora({"a": "one two", "b": ["three", "four"]})
    assert norm == {"a": ["one two"], "b": ["three", "four"]}
    profiles = build_corpus_profiles(candidates)
    assert profiles["author_mercer"].token_count > 50

    req = AnalysisRequest(
        target_text=suspect,
        candidates=candidates,
        rolling_window_size=45,
        rolling_step=20,
    )
    rep = run_stylo_analysis(req)
    assert rep["stylometry_summary"]["top_candidate"] == "author_mercer"
    assert inspect_stylo_bundle(rep["bundle"], verify=True)["envelope_count"] == 6

    runner = CliRunner()
    stdin_res = runner.invoke(
        stylo_cli.cli,
        ["analyze-json", "-", "--detail", "complete"],
        input=json.dumps({
            "target_text": "To be perfectly honest, the audit was completed.\u200b Needless to say, the audit was not started yet.",
            "candidates": candidates,
        }),
    )
    assert stdin_res.exit_code == 0, stdin_res.output
    stdin_rep = json.loads(stdin_res.output)
    assert stdin_rep["watermark_summary"]["invisible_marker_count"] == 1
    assert stdin_rep["rhetoric_summary"]["contradiction_count"] >= 1


def test_ingest_records_surfaces_50_doc_truncation() -> None:
    payload = {"records": [{"doc_id": f"d-{i:03d}", "author": "author_a", "text": f"Sample paragraph number {i}."} for i in range(55)]}
    _combined, env = ingest_records_payload(payload, source_label="test:55docs")
    data = env["facets"]["records_ingest"]["data"]
    assert data["document_count"] == 55
    assert data["documents_returned"] == 50
    assert data["documents_truncated"] is True
    assert len(data["documents"]) == 50
