"""Standalone pure-stdlib behavioral tests for _tools/viz_core and viz_cli.py."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_PATH = HARNESS_ROOT / ".agents" / "skills" / "exploratory-data-viz" / "scripts" / "viz_cli.py"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from viz_core import (  # noqa: E402
    VEGA_LITE_SCHEMA,
    VIZ_BUNDLE_SCHEMA,
    TargetFailure,
    analyze_correlations,
    build_visual_artifacts,
    chi_square_independence,
    export_kg_triples,
    linear_fit,
    load_table,
    pearson,
    run_pipeline,
    spearman,
    summarize_table,
    svg_bar,
    verify_bundle,
)


def test_stats_regression_chi_square_and_xss_escaping() -> None:
    xs = [1.0, 2.0, 3.0, 4.0, 5.0]
    ys = [2.0, 4.0, 6.0, 8.0, 10.0]
    assert pearson(xs, ys) == pytest.approx(1.0)
    assert spearman(xs, ys) == pytest.approx(1.0)
    fit = linear_fit(xs, ys)
    assert fit is not None
    assert fit["slope"] == pytest.approx(2.0)
    assert fit["intercept"] == pytest.approx(0.0)
    assert fit["r2"] == pytest.approx(1.0)

    chi = chi_square_independence(
        [("east", "ok")] * 10 + [("west", "err")] * 10 + [("east", "err")] * 1 + [("west", "ok")] * 1
    )
    assert chi is not None
    assert chi["p_value"] < 0.01
    assert chi["cramers_v"] > 0.7

    malicious = '<script>alert("xss")</script>'
    svg = svg_bar(malicious, malicious, [malicious, "ok"], [3.0, 1.0])
    assert "<script>" not in svg
    assert "&lt;script&gt;" in svg


def test_eda_correlations_charts_and_pipeline_bundle(tmp_path: Path) -> None:
    tbl = load_table(HARNESS_ROOT / "fixtures" / "acme_telemetry.csv")
    assert tbl.row_count == 10
    assert tbl.types["timestamp"] == "datetime"
    assert tbl.types["latency_ms"] == "numeric"

    eda_env = summarize_table(tbl)
    assert eda_env["evidence_id"].startswith("ev:")
    eda_data = eda_env["facets"]["eda_summary"]["data"]
    assert "latency_ms" in eda_data["outlier_columns"]

    corr_env = analyze_correlations(tbl)
    top_pair = corr_env["facets"]["correlations"]["data"]["top_pairs"][0]
    assert top_pair["pearson_r"] > 0.9 or top_pair["spearman_rho"] > 0.9

    chart_env, svgs, html_doc = build_visual_artifacts(tbl, eda_env, corr_env)
    c_data = chart_env["facets"]["charts"]["data"]
    assert c_data["chart_count"] >= 4
    assert "Content-Security-Policy" in html_doc
    assert any(ch["vega_lite"]["$schema"] == VEGA_LITE_SCHEMA for ch in c_data["charts"])
    assert len(svgs) == c_data["chart_count"]

    html_out = tmp_path / "report.html"
    svg_dir = tmp_path / "svgs"
    report = run_pipeline(
        HARNESS_ROOT / "fixtures" / "default_manifest.json",
        html_out=html_out,
        svg_dir=svg_dir,
    )
    assert report["schema"] == "viz_core.pipeline_report/1"
    assert report["bundle"]["schema"] == VIZ_BUNDLE_SCHEMA
    assert report["bundle_id"].startswith("vizb:")
    assert verify_bundle(report["bundle"])["valid"] is True
    assert html_out.is_file()
    assert any(svg_dir.glob("*.svg"))
    assert any(svg_dir.glob("*.vl.json"))

    kg = report["kg_triples"]
    assert kg["schema"] == "viz_core.kg_triples/1"
    assert any(t["object"] == "org:Acme Maritime Holdings, Inc." for t in kg["triples"])
    assert any(t["predicate"] == "strong_correlation" for t in kg["triples"])

    tampered = json.loads(json.dumps(report["bundle"]))
    tampered["case_id"] = "TAMPERED"
    with pytest.raises(TargetFailure) as exc:
        verify_bundle(tampered)
    assert exc.value.failure_kind == "integrity"


def test_viz_cli_roundtrip_on_records_and_manifest(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(CLI_PATH), "run-pipeline", "fixtures/acme_experiments.json", "--detail", "complete"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    payload = json.loads(proc.stdout)
    assert payload["bundle_id"].startswith("vizb:")
    assert payload["chart_count"] >= 3

    rep_file = tmp_path / "viz_report.json"
    rep_file.write_text(proc.stdout, encoding="utf-8")

    kg_proc = subprocess.run(
        [sys.executable, str(CLI_PATH), "kg-export", str(rep_file)],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    kg_doc = json.loads(kg_proc.stdout)
    assert kg_doc["schema"] == "viz_core.kg_triples/1"
    assert kg_doc["triple_count"] == export_kg_triples(payload["bundle"])["triple_count"]

    env_file = tmp_path / "envelope_episodes.json"
    env_file.write_text(
        json.dumps(
            {
                "schema": "envelope/1",
                "facets": {
                    "local_source": {
                        "data": {
                            "source_path": "snap_memory.json",
                            "records": [
                                {
                                    "episodes": [
                                        {"episode_id": "ep:1", "steps": 4, "retention": 0.91, "outcome": "verified"},
                                        {"episode_id": "ep:2", "steps": 7, "retention": 0.78, "outcome": "verified"},
                                        {"episode_id": "ep:3", "steps": 9, "retention": 0.99, "outcome": "verified"},
                                    ]
                                }
                            ],
                        }
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    env_tbl = load_table(env_file)
    assert env_tbl.name == "episodes"
    assert env_tbl.row_count == 3
    assert env_tbl.types["steps"] == "numeric"
