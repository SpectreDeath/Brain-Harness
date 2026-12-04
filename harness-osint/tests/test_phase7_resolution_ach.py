"""Phase 7 tests: entity resolution, source independence/circular reporting, ACH matrix & record rendering."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / ".agents" / "skills" / "agent-reach-browser-bridge" / "scripts"
sys.path.insert(0, str(ROOT / "_tools"))

from osint_core import (  # noqa: E402
    ach_matrix,
    case_bundle,
    entity_pivots,
    entity_resolution,
    envelope,
    provenance_eval,
    public_power,
    public_records,
    triage,
)


def test_entity_resolution_preserves_raw_names_and_marks_inferred(tmp_path: Path) -> None:
    sec_p = tmp_path / "sec.json"
    sec_p.write_text(json.dumps({"cik": "0001234567", "name": "Acme Global, Inc."}), encoding="utf-8")
    env_sec = public_records.inspect_corporate_filing(sec_p)

    usa_p = tmp_path / "usa.json"
    usa_p.write_text(json.dumps({
        "results": [{"Award ID": "AWD-77", "Recipient Name": "ACME GLOBAL LLC", "Recipient UEI": "UEI99887766", "Award Amount": 450000}]
    }), encoding="utf-8")
    env_usa = public_power.inspect_usaspending(usa_p)

    unrelated_p = tmp_path / "other.json"
    unrelated_p.write_text(json.dumps({"cik": "0009999999", "name": "Zenith Logistics Corp."}), encoding="utf-8")
    env_other = public_records.inspect_corporate_filing(unrelated_p)

    res = entity_resolution.resolve_entities([env_sec, env_usa, env_other])
    cl_d = res["facets"]["entity_clusters"]["data"]
    assert cl_d["cluster_count"] == 1
    cl = cl_d["clusters"][0]
    assert cl["inferred"] is True
    assert cl["canonical_name"] == "acme global"
    assert set(cl["raw_names"]) == {"ACME GLOBAL LLC", "Acme Global, Inc."}
    assert cl["confidence"] >= 0.65
    assert cl["linking_rules"][0]["rule"] == "normalized_org_name"


def test_source_independence_collapses_syndicated_circular_wire_and_splits_primary(tmp_path: Path) -> None:
    rss1 = tmp_path / "news1.xml"
    rss1.write_text(
        '<rss><channel><title>Portal A</title>'
        '<item><title>Acme Global Launches New Maritime Subsidiary</title><link>https://wire.example.net/story/1</link>'
        '<description>Via Reuters: Acme Global announced expansion.</description></item></channel></rss>',
        encoding="utf-8",
    )
    rss2 = tmp_path / "news2.xml"
    rss2.write_text(
        '<rss><channel><title>Mirror Blog</title>'
        '<item><title>Acme Global Launches New Maritime Subsidiary</title><link>https://mirror.example.org/repost</link>'
        '<description>Syndicated Reuters dispatch on Acme Global.</description></item></channel></rss>',
        encoding="utf-8",
    )
    sec_p = tmp_path / "sec.json"
    sec_p.write_text(json.dumps({"cik": "0001234567", "name": "Acme Global Inc."}), encoding="utf-8")

    from osint_core import archive_media
    e1 = archive_media.inspect_news_feed(rss1)
    e2 = archive_media.inspect_news_feed(rss2)
    e3 = public_records.inspect_corporate_filing(sec_p)

    si_circ = provenance_eval.evaluate_source_independence([e1, e2])
    d_circ = si_circ["facets"]["source_independence"]["data"]
    assert d_circ["raw_capture_count"] == 2
    assert d_circ["effective_independent_sources"] == 1
    assert d_circ["circular_reporting_risk"] == "high"
    assert "shared_syndicated_headline" in d_circ["circular_clusters"][0]["circular_indicators"]

    si_mixed = provenance_eval.evaluate_source_independence([e1, e2, e3])
    d_mixed = si_mixed["facets"]["source_independence"]["data"]
    assert d_mixed["effective_independent_sources"] == 2
    assert d_mixed["circular_reporting_risk"] == "medium"
    assert d_mixed["tier_counts"]["tier_1_primary"] == 1
    assert d_mixed["tier_counts"]["tier_3_secondary"] == 2


def test_ach_matrix_scoring_rendering_and_cli(tmp_path: Path) -> None:
    sec_p = tmp_path / "sec.json"
    sec_p.write_text(json.dumps({"cik": "0001234567", "name": "Acme Global, Inc.", "website": "https://acme.example.com"}), encoding="utf-8")
    env1 = public_records.inspect_corporate_filing(sec_p)

    usa_p = tmp_path / "usa.json"
    usa_p.write_text(json.dumps({"results": [{"Award ID": "AWD-1", "Recipient Name": "Acme Global LLC", "Award Amount": 120000}]}), encoding="utf-8")
    env2 = public_power.inspect_usaspending(usa_p)

    hyps = [
        {"id": "H1", "label": "Acme Global is an active US federal vendor", "support_keywords": ["acme global", "awd-1"], "contradict_keywords": ["dissolved"]},
        {"id": "H2", "label": "Acme Global has zero federal contracts", "support_keywords": ["unrelated"], "contradict_keywords": ["awd-1", "federal_awards"]},
    ]
    ach_env = ach_matrix.build_ach_matrix([env1, env2], hyps)
    ach_d = ach_env["facets"]["ach_matrix"]["data"]
    assert ach_d["leading_hypothesis_id"] == "H1"
    r1, r2 = ach_d["rankings"]
    assert r1["hypothesis_id"] == "H1" and r1["inconsistent_count"] == 0 and r1["consistent_count"] == 2
    assert r2["hypothesis_id"] == "H2" and r2["inconsistent_count"] == 1
    assert env2["evidence_id"] in r2["disconfirming_evidence_ids"]

    # Pack into bundle with Phase 7 artifacts and render both Markdown card & HTML brief
    cl_env = entity_resolution.resolve_entities([env1, env2])
    ind_env = provenance_eval.evaluate_source_independence([env1, env2])
    bundle = case_bundle.pack_case_bundle([env1, env2, cl_env, ind_env, ach_env], case_metadata={"case_id": "PHASE7-CASE"})
    md = case_bundle.render_case_record_markdown(bundle, case_id="PHASE7-CASE")
    assert "## Entity Clusters (`HYPOTHESIS [UNVERIFIED]`)" in md
    assert "## Source Independence & Circular Reporting" in md
    assert "## Analysis of Competing Hypotheses (`ACH`)" in md
    assert "| #1 | `H1`" in md

    html_out = triage.render_osint_brief_html(bundle)
    assert "Analysis of Competing Hypotheses (ACH)" in html_out
    assert "Source Independence" in html_out

    # CLI verification
    e1_p = tmp_path / "e1.json"
    e2_p = tmp_path / "e2.json"
    h_p = tmp_path / "hyps.json"
    e1_p.write_text(json.dumps(env1), encoding="utf-8")
    e2_p.write_text(json.dumps(env2), encoding="utf-8")
    h_p.write_text(json.dumps(hyps), encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "osint_entities.py"), "ach", str(e1_p), str(e2_p), "--hypotheses", str(h_p)],
        capture_output=True, text=True, check=True,
    )
    cli_ach = json.loads(proc.stdout)
    assert cli_ach["facets"]["ach_matrix"]["data"]["leading_hypothesis_id"] == "H1"
