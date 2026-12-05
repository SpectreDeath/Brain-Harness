"""5-part harness structural diagnostics & 4-gate behavioral pipeline audit."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure, sanitize_path


def diagnose_harness_directory(harness_dir: str | Path) -> dict[str, Any]:
    """Audit a materialized harness directory against the 5-part architecture and 4 behavioral gates."""
    root = Path(harness_dir)
    if not root.is_dir():
        raise TargetFailure("selection", f"Expected harness directory, got {sanitize_path(root)}", operation="diagnose_harness_directory", path=root)

    p1_instruction = (root / "AGENTS.md").is_file() and (root / "CONTEXT.md").is_file() and (root / "README.md").is_file()
    p2_seams = (root / "_tools").is_dir() and (root / ".agents" / "skills").is_dir()
    p3_gates = (root / "tests").is_dir() and any((root / "tests").glob("test_*.py"))
    p4_provenance = (root / "docs" / "PROVENANCE.md").is_file() and (root / ".harness").is_dir()
    p5_boundary = (root / "dock.yaml").is_file()

    parts = {
        "P1_instruction_contract": p1_instruction,
        "P2_tool_seams": p2_seams,
        "P3_verification_gates": p3_gates,
        "P4_memory_provenance": p4_provenance,
        "P5_boundary_isolation": p5_boundary,
    }
    has_core = any(d.is_dir() and d.name.endswith("_core") for d in (root / "_tools").iterdir()) if (root / "_tools").is_dir() else False
    has_fixtures = (root / "fixtures").is_dir()

    gates = {
        "G1_credential_free_dock": p5_boundary,
        "G2_deterministic_fixtures": has_fixtures,
        "G3_drift_telemetry": (root / ".harness" / "spawn_tree_digest.json").is_file(),
        "G4_pure_stdlib_core": has_core,
    }
    score = round((sum(parts.values()) + sum(gates.values())) / (len(parts) + len(gates)), 4)

    facets = {
        "harness_diagnostics": make_facet(
            "harness_diagnostics",
            {
                "harness_name": root.name,
                "five_parts": parts,
                "four_gates": gates,
                "maturity_score": score,
                "all_5_parts_present": all(parts.values()),
                "all_4_gates_present": all(gates.values()),
            },
            coverage=CoverageDeclaration.complete("diagnostics"),
            item_count=len(parts) + len(gates),
        )
    }
    return make_envelope(
        target_path=str(root),
        detected_kind="harness_diagnostics",
        facets=facets,
        signatures=[make_signature("5part_4gate", root.name, {"score": score})],
        source_mode="static_analysis",
        sha256=sha256_hex(json.dumps({"parts": parts, "gates": gates}, sort_keys=True)),
    )
