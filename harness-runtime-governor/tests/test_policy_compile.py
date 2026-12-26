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
