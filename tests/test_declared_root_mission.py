from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
PORTAL_TOOLS = REPO_ROOT / "harness-portal-hub" / "_tools"
if str(PORTAL_TOOLS) not in sys.path:
    sys.path.insert(0, str(PORTAL_TOOLS))

from portal_core.connections import adapt_connection, bind_connection, bind_root, list_connections, verify_connection  # noqa: E402
from portal_core.io_guard import TargetFailure  # noqa: E402


def test_declared_external_root_mission_recipe_and_tamper_gate(tmp_path: Path) -> None:
    """Exercise a declared external root (root_count 0 -> 1) in place without copying data into the repo."""
    ext_root = tmp_path / "external_case_root"
    ext_root.mkdir()
    sample = ext_root / "case_a_records.json"
    sample.write_text(
        json.dumps([
            {"id": "rec-1", "subject": "Subject-1", "role": "operator"},
            {"id": "rec-2", "subject": "Subject-2", "role": "reviewer"},
        ]),
        encoding="utf-8",
    )

    # Separate scratch workspace from the external root so the root is genuinely outside the workspace
    ws = tmp_path / "workspace"
    ws.mkdir()
    reg_path = ws / "connections.json"
    bind_root(ws, root_id="ext_case_a", root_path=ext_root, registry_path=reg_path, max_files=10, max_bytes=65536)
    bind_connection(
        ws,
        name="ext-case-a-records",
        target_path="case_a_records.json",
        root_id="ext_case_a",
        registry_path=reg_path,
        description="Generic external root fixture bound in place.",
    )
    listed = list_connections(ws, registry_path=reg_path)
    assert listed["root_count"] == 1
    assert listed["connection_count"] == 1

    # Verify portal_core resolves + adapts the external root in place without copying data into the workspace
    ver = verify_connection(ws, "conn:ext-case-a-records", registry_path=reg_path)
    assert ver["verified"] is True
    assert ver["integrity_level"] == "hash-verified"

    adapted = adapt_connection(
        ws,
        "conn:ext-case-a-records",
        output_port="kg_triples/1",
        registry_path=reg_path,
        limit=10,
    )
    assert adapted["triple_count"] > 1
    assert any(t["object"] == "Subject-1" for t in adapted["triples"])
    assert not (ws / "case_a_records.json").exists()

    # Tamper external file in place -> verify fails closed with integrity error
    sample.write_text(json.dumps([{"id": "rec-1", "subject": "Tampered", "role": "operator"}]), encoding="utf-8")
    with pytest.raises(TargetFailure, match="SHA-256 mismatch"):
        verify_connection(ws, "conn:ext-case-a-records", registry_path=reg_path)
