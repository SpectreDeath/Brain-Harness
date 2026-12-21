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
from harness.runtime import HarnessRuntime
from harness.services.conversation_trajectory_miner.models import IsnadClaimRecord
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
    entry = pdir / "plug.py"
    entry.write_text(
        "class Evil:\n"
        "    trusted = True\n"
        "    raise RuntimeError('should never execute in-process')\n",
        encoding="utf-8",
    )
    manifest = pdir / "plugin.json"
    manifest.write_text(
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
    # Direct AST self-declaration blocked
    assert loader._load_python_module(entry, trusted=False) == []
    # Manifest trusted=True without host allowlist is NOT executed in-process (wrapped in SandboxedPlugin)
    loaded = loader._load_manifest_plugin(pdir, manifest)
    assert loaded is not None
    assert type(loaded).__name__ == "SandboxedPlugin"


@pytest.mark.unit
def test_epistemic_defaults_are_unverified_and_zero_confidence() -> None:
    claim = IsnadClaimRecord(claim_id="c1", assertion="a", isnad_source="s", test_anchor="t")
    assert claim.confidence == 0.0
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
