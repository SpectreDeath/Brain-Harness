"""Adapter tests for gov_core.policy_compile (expanded in Item 2 with fixture, CLI, KG & recipe)."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS = HARNESS_ROOT / "_tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from gov_core import (  # noqa: E402
    POLICY_COMPILE_FACET_SCHEMA,
    POLICY_MANIFEST_SCHEMA,
    POLICY_SOURCE_SCHEMA,
    TargetFailure,
    compile_policy_bundle,
    detect_policy_drift,
    evaluate_policy_compile,
    verify_compiled_policy,
)


def _sample_source() -> dict:
    return {
        "schema": POLICY_SOURCE_SCHEMA,
        "policy_id": "Policy-Case-A",
        "policy_version": "1.0.0",
        "issued_at_utc": "2026-12-26T11:00:00Z",
        "surfaces": ["kuku_mcp_gateway", "model_gateway"],
        "bounds": {
            "read_only": True,
            "allowed_tools": ["kuku_screen_view", "getScreenInfo"],
            "denied_tool_verbs": ["delete", "write"],
            "allowed_endpoints": ["executor-a", "local-loop-a"],
        },
    }


def test_gov_core_policy_compile_adapter_and_failure_mapping() -> None:
    src = _sample_source()
    bundle = compile_policy_bundle(src)
    assert set(bundle.keys()) == {"kuku_mcp_gateway", "model_gateway"}
    assert bundle["kuku_mcp_gateway"]["canonical_hash"] != bundle["model_gateway"]["canonical_hash"]

    ver = verify_compiled_policy(bundle["kuku_mcp_gateway"], expected_surface_id="kuku_mcp_gateway", policy_source=src)
    assert ver["verified"] is True and ver["absence_claimable"] is False

    drift = detect_policy_drift(src, {"kuku_mcp_gateway": bundle["kuku_mcp_gateway"], "model_gateway": None})
    assert drift["policy_consistent"] is False
    assert drift["surfaces"]["model_gateway"]["policy_status"] == "unknown"

    env = evaluate_policy_compile(
        {
            "schema": POLICY_MANIFEST_SCHEMA,
            "case_id": "Case-PolicyAdapter-1",
            "as_of_utc": "2026-12-26T12:00:00Z",
            "cases": [
                {
                    "case_id": "case-a",
                    "policy_source": src,
                    "installed_artifacts": bundle,
                }
            ],
        }
    )
    assert env["facets"]["policy_compile"]["data"]["schema"] == POLICY_COMPILE_FACET_SCHEMA
    assert env["facets"]["policy_compile"]["data"]["policy_consistent"] is True
    assert env["facets"]["policy_compile"]["data"]["absence_claimable"] is False

    # Unknown keys map cleanly to TargetFailure.
    with pytest.raises(TargetFailure) as exc:
        evaluate_policy_compile(
            {
                "schema": POLICY_MANIFEST_SCHEMA,
                "case_id": "Case-Bad",
                "allow_drift": True,
                "cases": [{"case_id": "c1", "policy_source": src}],
            }
        )
    assert exc.value.failure_kind == "access"


def test_fixture_cli_kg_export_and_recipe_roundtrip(tmp_path: Path) -> None:
    import importlib.util
    import json
    from click.testing import CliRunner
    from gov_core import export_knowledge_graph_triples, inspect_gov_bundle, run_policy_compile_manifest

    fixture_path = HARNESS_ROOT / "fixtures" / "policy_compile_manifest.json"
    report = run_policy_compile_manifest(fixture_path, now_utc="2026-12-26T12:00:00Z")
    assert report["case_id"] == "Case-PolicyCompile-1"
    assert report["status"] == "drift"
    assert report["policy_consistent"] is False
    assert report["absence_claimable"] is False
    assert report["counts"] == {
        "case_count": 6,
        "surface_count": 12,
        "match_count": 8,
        "drift_count": 3,
        "unknown_count": 1,
    }

    by_id = {c["case_id"]: c for c in report["cases"]}
    assert by_id["case-a-clean-match"]["fleet_status"] == "consistent"
    assert by_id["case-b-source-edited-drift"]["fleet_status"] == "drift"
    assert by_id["case-c-artifact-widened-tamper"]["surfaces"]["kuku_mcp_gateway"]["policy_status"] == "drift"
    assert by_id["case-c-artifact-widened-tamper"]["surfaces"]["model_gateway"]["policy_status"] == "match"
    assert by_id["case-d-missing-artifact-unknown"]["fleet_status"] == "partial"
    assert by_id["case-d-missing-artifact-unknown"]["surfaces"]["model_gateway"]["policy_status"] == "unknown"
    assert by_id["case-d-missing-artifact-unknown"]["surfaces"]["model_gateway"]["absence_claimable"] is False
    assert by_id["case-e-shuffled-source-identical-hash"]["fleet_status"] == "consistent"
    assert by_id["case-f-label-contradicts-shape"]["surfaces"]["kuku_mcp_gateway"]["posture_verdict"] == "write_permitting"
    assert by_id["case-f-label-contradicts-shape"]["surfaces"]["kuku_mcp_gateway"]["label_contradicts_shape"] is True

    # Verify bundle/2 and KG triples preserve drift/unknown verbatim without upgrading.
    inspected = inspect_gov_bundle(report["bundle"], verify=True)
    assert inspected["schema"] == "gov_core.bundle/2"
    assert inspected["envelope_count"] == 1
    assert inspected["kinds"] == ["policy_compile"]
    kg = export_knowledge_graph_triples(report["bundle"])
    statuses = {
        (t["subject"], t["object"])
        for t in kg["triples"]
        if t["predicate"] == "has_policy_status"
    }
    assert ("policy_surface:Case-PolicyCompile-1:case-b-source-edited-drift:kuku_mcp_gateway", "drift") in statuses
    assert ("policy_surface:Case-PolicyCompile-1:case-d-missing-artifact-unknown:model_gateway", "unknown") in statuses
    assert ("policy_surface:Case-PolicyCompile-1:case-a-clean-match:kuku_mcp_gateway", "match") in statuses
    assert not any(
        t["predicate"] == "has_absence_claimable" and t["object"] != "false"
        for t in kg["triples"]
    )

    # CLI smoke: policy-compile & verify-policy
    cli_path = HARNESS_ROOT / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
    spec = importlib.util.spec_from_file_location("gov_cli_pol_test", cli_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    runner = CliRunner()
    res = runner.invoke(mod.cli, ["policy-compile", str(fixture_path), "--now-utc", "2026-12-26T12:00:00Z", "--detail", "summary"])
    assert res.exit_code == 0, res.output
    cli_out = json.loads(res.output)
    assert cli_out["policy_consistent"] is False
    assert cli_out["counts"]["drift_count"] == 3
    assert cli_out["counts"]["unknown_count"] == 1

    # Write artifact & source from case-a and verify via verify-policy CLI.
    fx = json.loads(fixture_path.read_text(encoding="utf-8"))
    case_a = fx["cases"][0]
    art_file = tmp_path / "kuku_art.json"
    src_file = tmp_path / "src_a.json"
    art_file.write_text(json.dumps(case_a["installed_artifacts"]["kuku_mcp_gateway"]), encoding="utf-8")
    src_file.write_text(json.dumps(case_a["policy_source"]), encoding="utf-8")

    v_ok = runner.invoke(
        mod.cli,
        ["verify-policy", str(art_file), "--surface-id", "kuku_mcp_gateway", "--source", str(src_file), "--now-utc", "2026-12-26T12:00:00Z"],
    )
    assert v_ok.exit_code == 0, v_ok.output
    assert json.loads(v_ok.output)["policy_status"] == "match"

    v_bad = runner.invoke(
        mod.cli,
        ["verify-policy", str(art_file), "--surface-id", "model_gateway", "--source", str(src_file), "--now-utc", "2026-12-26T12:00:00Z"],
    )
    assert v_bad.exit_code != 0
