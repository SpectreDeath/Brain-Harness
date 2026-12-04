"""Phase 8 tests: end-to-end case pipeline, synthetic reference fixtures, records showcase & dock validation."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / ".agents" / "skills" / "agent-reach-browser-bridge" / "scripts"
sys.path.insert(0, str(ROOT / "_tools"))

from osint_core import case_bundle, osint_pipeline  # noqa: E402


def test_run_osint_case_pipeline_with_reference_fixtures(tmp_path: Path) -> None:
    manifest = ROOT / "fixtures" / "case_manifest.json"
    assert manifest.is_file()

    out_dir = tmp_path / "case_out"
    res = osint_pipeline.run_osint_case_pipeline(manifest, output_dir=out_dir)
    assert res["case_id"] == "OSINT-DEMO-001"
    assert res["raw_capture_count"] == 7
    assert res["bundle_entry_count"] == 11

    summ = res["summary"]
    assert summ["effective_independent_sources"] == 6
    assert summ["circular_reporting_risk"] == "medium"
    assert summ["entity_cluster_count"] == 1
    assert summ["entity_pivot_count"] == 1
    assert summ["leading_hypothesis_id"] == "H1"
    assert summ["kg_triple_count"] >= 10
    assert summ["isnad_claim_count"] >= 10

    for fname in ("case_bundle.json", "case_card.md", "osint_brief.html", "kg_triples.json", "geospatial.geojson", "isnad_claims.json"):
        assert (out_dir / fname).is_file(), f"Missing pipeline export {fname}"

    loaded_bundle = json.loads((out_dir / "case_bundle.json").read_text(encoding="utf-8"))
    case_bundle.inspect_case_bundle(loaded_bundle, verify_integrity=True)

    # CLI verification
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "osint_triage.py"), "run-case", str(manifest), "--detail", "summary"],
        capture_output=True, text=True, check=True,
    )
    cli_out = json.loads(proc.stdout)
    assert cli_out["case_id"] == "OSINT-DEMO-001"
    assert cli_out["summary"]["leading_hypothesis_id"] == "H1"


def test_reference_case_record_and_dock_entrypoint() -> None:
    demo_card = ROOT / "records" / "case-demo-osint.md"
    assert demo_card.is_file()
    card_txt = demo_card.read_text(encoding="utf-8")
    assert "case_id: OSINT-DEMO-001" in card_txt
    assert "## Entity Clusters (`HYPOTHESIS [UNVERIFIED]`)" in card_txt
    assert "## Analysis of Competing Hypotheses (`ACH`)" in card_txt

    rec_index = (ROOT / "records" / "_index.md").read_text(encoding="utf-8")
    assert "case-demo-osint.md" in rec_index

    dock_txt = (ROOT / "dock.yaml").read_text(encoding="utf-8")
    assert "triage-fixtures:" in dock_txt
