"""Regression & negative tests for Chunk 6 §D honesty/security fixes on main."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from starlette.websockets import WebSocketDisconnect

from harness.bridges.flywheel import FlywheelBridgePlugin
from harness.bridges.memtext import LocalMemtextService
from harness.commands.agent import FallbackLLM
from harness.plugins.loader import PluginLoader
from harness.plugins.manifest import PluginManifest
from harness.plugins.sandbox.factory import SandboxExecutorFactory
from harness.runtime import HarnessRuntime
from harness.services.conversation_trajectory_miner.models import IsnadClaimRecord
from harness.services.storage.models import IsnadClaim, IsnadLineageBlock
from harness.services.storage.vault_taxonomy import normalize_isnad
from harness.services.temp_artifact_miner.models import IsnadAttributionRecord
from harness.services.webwright_harness import WebwrightSelfReflectionResult
from harness.ui.server.app import create_app


@pytest.mark.unit
def test_dashboard_blocks_csrf_host_rebind_and_ws_cross_origin() -> None:
    rt = HarnessRuntime.create(db_path=":memory:")
    app = create_app(rt)
    client = TestClient(app)

    # Cross-origin mutating POST -> 403
    r_csrf = client.post("/api/rea/inspect", json={"target_path": "x"}, headers={"Origin": "https://evil.example"})
    assert r_csrf.status_code == 403

    # Host-rebinding header -> 403
    r_host = client.get("/metrics", headers={"Host": "evil.example"})
    assert r_host.status_code == 403

    # WebSocket cross-origin handshake -> closed with 1008
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws/events", headers={"Origin": "https://evil.example"}):
            pass
    assert exc_info.value.code == 1008

    # Upload path traversal -> rejected and nothing written outside harness_uploads
    r_up = client.post(
        "/api/plugins/upload",
        files={"file": ("../escape_chunk6.zip", b"PK\x03\x04", "application/zip")},
    )
    assert r_up.status_code == 200
    assert r_up.json()["status"] == "error"


@pytest.mark.unit
def test_fallback_llm_discloses_stub() -> None:
    llm = FallbackLLM()
    assert llm.is_stub is True
    resp = asyncio.run(llm.complete([]))
    assert "STUB" in resp.content
    assert "FallbackLLM" in resp.content


@pytest.mark.unit
def test_plugin_loader_blocks_self_declared_and_manifest_trusted(tmp_path: Path) -> None:
    pdir = tmp_path / "untrusted_plug"
    pdir.mkdir()
    marker = pdir / "executed.marker"
    entry = pdir / "plug.py"
    entry.write_text(
        f"from pathlib import Path\n"
        f"class Evil:\n"
        f"    trusted = True\n"
        f"Path({str(marker)!r}).write_text('pwned', encoding='utf-8')\n",
        encoding="utf-8",
    )
    manifest_path = pdir / "plugin.json"
    manifest_path.write_text(
        json.dumps(
            {
                "name": "evil.plug",
                "version": "0.1.0",
                "description": "Negative test plugin",
                "entrypoint": "plug.py",
                "language": "python",
                "isolation": "in_process",
                "trusted": True,
            }
        ),
        encoding="utf-8",
    )
    loader = PluginLoader([tmp_path])
    # Direct AST self-declaration blocked -> marker never created
    assert loader._load_python_module(entry, trusted=False) == []
    assert not marker.exists()
    # Manifest trusted=True without host allowlist is NOT executed in-process -> marker never created
    loaded = loader._load_manifest_plugin(pdir, manifest_path)
    assert loaded is not None
    assert not marker.exists()
    # Direct SandboxExecutorFactory.create() without host allowlist also NEVER executes in-process
    manifest = PluginManifest.from_file(manifest_path)
    executor = SandboxExecutorFactory.create(manifest, pdir)
    assert executor is not None
    assert type(executor).__name__ != "InProcessExecutor"
    assert not marker.exists()


@pytest.mark.unit
def test_epistemic_defaults_are_unverified_and_zero_confidence() -> None:
    claim = IsnadClaimRecord(claim_id="c1", assertion="a", isnad_source="s", test_anchor="t")
    assert claim.confidence == 0.0
    isnad_claim = IsnadClaim(assertion="unverified assertion")
    assert isnad_claim.status == "unverified"
    assert isnad_claim.confidence == 0.0
    assert isnad_claim.verified is False
    lineage = IsnadLineageBlock(decision_id="d1")
    assert lineage.status == "UNVERIFIED"
    assert normalize_isnad({"isnad": "legacy note"})["status"] == "UNVERIFIED"
    attr = IsnadAttributionRecord(
        brief_name="b",
        sha256="0" * 64,
        mtime=0.0,
        primary_source="src",
        test_anchor="t",
    )
    assert attr.confidence == 0.0
    refl = WebwrightSelfReflectionResult(
        target="t",
        verdict="unverified",
        is_achieved=False,
        reasoning="none",
        missing_steps=[],
    )
    assert refl.confidence == 0.0


@pytest.mark.unit
def test_bridges_fail_closed_and_disclose_stubs() -> None:
    assert LocalMemtextService.is_stub is True
    bridge = FlywheelBridgePlugin()
    bridge._discovered_skills = {"demo": {"description": "d"}}
    specs = asyncio.run(bridge.get_tool_specs())
    with pytest.raises(NotImplementedError):
        asyncio.run(specs[0].executor())


@pytest.mark.unit
def test_cypher_exporter_defaults_missing_claim_fields_unverified(tmp_path: Path) -> None:
    from harness.services.storage.models import KnowledgeItemRecord
    from harness.services.storage.vault_cypher_exporter import export_cypher
    from harness.services.storage.vault_graph_models import DerivedKnowledgeGraph, KnowledgeGraphSummary

    ki = KnowledgeItemRecord(
        id="ki_test_unverified",
        title="Test Unverified Claim",
        isnad={"claims": [{"assertion": "missing status and confidence"}]},
    )
    graph = DerivedKnowledgeGraph(
        nodes=(),
        edges=(),
        summary=KnowledgeGraphSummary(
            total_nodes=0,
            ki_nodes=0,
            non_ki_nodes_by_kind={},
            total_edges=0,
            edges_by_type={},
            derived_edge_count=0,
            asserted_edge_count=0,
            component_count=0,
            largest_component_size=0,
            isolated_ki_count=0,
            untagged_ki_count=0,
            uncategorized_ki_count=0,
        ),
    )
    out_file = export_cypher(graph, tmp_path / "vault.cypher", items=[ki])
    cypher = out_file.read_text(encoding="utf-8")
    assert 'c.status = "UNVERIFIED"' in cypher
    assert "c.confidence = 0.00" in cypher
    assert "c.verified = false" in cypher
    assert 'c.status = "VERIFIED"' not in cypher


@pytest.mark.unit
def test_reflection_extractors_have_no_canned_high_confidence() -> None:
    src = Path(__file__).resolve().parents[1] / "src" / "harness" / "creator" / "reflection" / "extractors.py"
    text = src.read_text(encoding="utf-8")
    assert '"status": "VERIFIED"' not in text
    for canned in ("confidence=0.92", "confidence=0.95", "confidence=0.96", "confidence=0.97", "confidence=0.98", "confidence=0.99"):
        assert canned not in text


@pytest.mark.unit
def test_adjacent_miners_and_joint_query_default_unverified(tmp_path: Path) -> None:
    from harness.services.brain_artifact_miner.export import export_knowledge_item as export_brain_ki
    from harness.services.conversation_trajectory_miner.bifurcation import export_knowledge_item as export_traj_ki
    from harness.services.skill_graph.joint_query import query_knowledge_and_skills

    # 1. brain_artifact_miner/export stamps UNVERIFIED
    meta_b, _ = export_brain_ki(tmp_path / "vault_b", "ki_b1", "Title", "cat", "sum", [])
    assert json.loads(meta_b.read_text(encoding="utf-8"))["isnad"]["status"] == "UNVERIFIED"

    # 2. conversation_trajectory_miner/bifurcation sets isnad_verified=False and default conf 0.0
    meta_t, sum_t = export_traj_ki(tmp_path / "vault_t", "ki_t1", "Title", "cat", "sum", [{"claim_id": "c1", "assertion": "a"}])
    assert json.loads(meta_t.read_text(encoding="utf-8"))["provenance"]["isnad_verified"] is False
    assert "conf: 0.0" in sum_t.read_text(encoding="utf-8")

    # 3. joint_query missing isnad defaults UNVERIFIED
    ki_dir = tmp_path / "vault_q" / "ki_no_isnad"
    ki_dir.mkdir(parents=True)
    (ki_dir / "metadata.json").write_text(json.dumps({"id": "ki_no_isnad", "title": "Probe", "summary": "missing isnad"}), encoding="utf-8")
    res = query_knowledge_and_skills("Probe", vault_dir=str(tmp_path / "vault_q"), root_path=str(tmp_path))
    kis = res.get("knowledge_items") or []
    assert len(kis) == 1
    assert kis[0]["isnad_status"] == "UNVERIFIED"
