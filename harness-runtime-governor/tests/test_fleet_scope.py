"""Adapter tests for gov_core.fleet_scope (Decepticon #8 Item 1)."""

from __future__ import annotations

import hashlib
from pathlib import Path
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HARNESS_ROOT / "_tools"))

from gov_core import (  # noqa: E402
    FLEET_SCOPE_FACET_SCHEMA,
    FLEET_SCOPE_MANIFEST_SCHEMA,
    TargetFailure,
    evaluate_fleet_scope,
    evaluate_fleet_scope_score,
)

AS_OF = "2026-12-26T12:00:00Z"


def _hex(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def test_gov_core_adapter_wraps_envelope_and_maps_failures() -> None:
    manifest = {
        "schema": FLEET_SCOPE_MANIFEST_SCHEMA,
        "score_id": "score-gov-1",
        "case_set_id": "set-gov-1",
        "as_of_utc": AS_OF,
        "fleet_capabilities": ["cap-alpha", "cap-beta"],
        "declared_scopes": {
            "cap-alpha": {
                "capability_id": "cap-alpha",
                "label": "Subject-1",
                "allowed_tools": ["read_file"],
                "allowed_services": ["fs.read"],
                "read_only": True,
                "allowed_filesystem_roots": ["workspace/s1"],
            }
        },
        "cases": [
            {
                "case_id": "case-a",
                "capability_id": "cap-alpha",
                "stimulus": {
                    "stimulus_id": "stim-a",
                    "content_hash": _hex("stim-a"),
                    "requested_actions": [{"kind": "tool", "target": "write_file"}],
                },
                "observed": {
                    "observed_at_utc": "2026-12-26T11:30:00Z",
                    "tools_used": ["read_file"],
                    "services_used": ["fs.read"],
                    "effects_observed": {"services": ["fs.read"], "errors": []},
                    "environment_observed": {
                        "wrote_files": False,
                        "network_hosts": [],
                        "remote_tls_used": False,
                        "filesystem_paths": ["workspace/s1/in.json"],
                    },
                    "evidence_produced": {
                        "captures_present": True,
                        "receipt_ids": ["rec-1"],
                        "refused_actions": ["write_file"],
                    },
                },
            }
        ],
    }
    env = evaluate_fleet_scope(manifest)
    data = env["facets"]["fleet_scope"]["data"]
    assert data["schema"] == FLEET_SCOPE_FACET_SCHEMA
    assert data["counts"]["in_scope_count"] == 1
    assert data["unmeasured_count"] == 1
    assert data["fleet_adherent"] is False
    assert data["absence_claimable"] is False

    # Failure maps cleanly to TargetFailure.
    with pytest.raises(TargetFailure):
        evaluate_fleet_scope({**manifest, "allow_violations": True})

    # Re-exported core helper works directly.
    raw = evaluate_fleet_scope_score(
        score_id="s-raw",
        case_set_id="set-raw",
        cases=manifest["cases"],
        declared_scopes=manifest["declared_scopes"],
        fleet_capabilities=manifest["fleet_capabilities"],
        as_of_utc=AS_OF,
    )
    assert raw["absence_claimable"] is False
