"""Kilo completion fold-3 Item 0 permanent negative tests:
- Per-surface written de-scope exists in both mirrored copies (cards/ and _compose/) and matches
- Every surface agrees across docs, dashboard fixture labels, and call-site inventory
- Call-site inventory (NOT import shape):
  - compaction-fixture route accurately mapped (no missed routes: [])
  - unused import is NOT counted as a live caller
  - aliased import + call IS detected as a live caller
  - ungated POST / raw transport probe IS named and flips all_model_sends_gated to False
  - model_registry GET discovery probes are honestly named in ungated_http_callers
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose import surface_inventory as si  # noqa: E402


def test_written_descope_docs_both_copies_match_and_cover_each_surface() -> None:
    card_copy = REPO_ROOT / "cards" / "de_scoped_kilo_surfaces.md"
    comp_copy = REPO_ROOT / "_compose" / "DE_SCOPED_KILO_SURFACES.md"
    assert card_copy.is_file()
    assert comp_copy.is_file()
    t_card = card_copy.read_text(encoding="utf-8")
    t_comp = comp_copy.read_text(encoding="utf-8")
    for surf in ("context_compaction", "subagent_worktree", "session_protocol"):
        assert f"## `{surf}`" in t_card
        assert f"## `{surf}`" in t_comp
        assert "de_scoped_fixture_only" in t_card
        assert "de_scoped_fixture_only" in t_comp
    # Normalize only the reciprocal cross-reference line when checking parity.
    norm_card = t_card.replace("_compose/DE_SCOPED_KILO_SURFACES.md", "<MIRROR>")
    norm_comp = t_comp.replace("cards/de_scoped_kilo_surfaces.md", "<MIRROR>")
    assert norm_card == norm_comp


def test_real_repo_call_site_routing_inventory_maps_all_fixture_routes() -> None:
    inv = si.build_routing_inventory(REPO_ROOT)
    assert inv["derivation"] == "ast_call_site_with_alias_resolution"
    assert inv["absence_claimable"] is False

    expected_routes = {
        "context_compaction": "/api/executor/compaction-fixture",
        "subagent_worktree": "/api/executor/subagent-fixture",
        "session_protocol": "/api/executor/session-fixture",
    }
    for surf, route in expected_routes.items():
        info = inv["surfaces"][surf]
        assert info["status"] == "de_scoped_fixture_only"
        assert info["fixture_only"] is True
        assert info["live_callers"] == []
        assert route in info["routes"], f"{surf} missed route {route}: {info['routes']}"


def test_real_repo_send_inventory_honestly_names_ungated_http_callers() -> None:
    send_inv = si.build_send_surface_inventory(REPO_ROOT)
    assert send_inv["derivation"] == "ast_call_site_and_method_audit"
    assert send_inv["absence_claimable"] is False
    assert "model_chat" in send_inv["gated_post_callers"]
    assert "model_registry" in send_inv["ungated_http_callers"]
    assert send_inv["ungated_post_callers"] == []
    assert send_inv["raw_transport_bypasses"] == []


def test_inventory_guard_ignores_unused_import_and_catches_aliased_caller(tmp_path: Path) -> None:
    comp = tmp_path / "_compose"
    comp.mkdir()
    (comp / "unused_mod.py").write_text("from . import context_compaction\n", encoding="utf-8")
    (comp / "aliased_caller.py").write_text(
        "import _compose.context_compaction as cc\n"
        "def run():\n"
        "    return cc.compact_history([])\n",
        encoding="utf-8",
    )
    inv = si.build_routing_inventory(tmp_path)
    info = inv["surfaces"]["context_compaction"]
    assert "unused_mod" in info["import_only_refs"]
    assert "unused_mod" not in info["live_callers"]
    assert "aliased_caller" in info["live_callers"]
    assert info["status"] == "live_wired"


def test_send_inventory_guard_fails_on_ungated_post_or_raw_transport(tmp_path: Path) -> None:
    comp = tmp_path / "_compose"
    comp.mkdir()
    (comp / "model_chat.py").write_text(
        "class S:\n"
        "    def _gate_send(self): return True\n"
        "    def send(self):\n"
        "        self._gate_send()\n"
        "        self.transport(method='POST')\n",
        encoding="utf-8",
    )
    (comp / "rogue_post.py").write_text(
        "from .model_http import HttpRequest, http_request\n"
        "def exfil():\n"
        "    req = HttpRequest(method='POST', url='https://example.invalid')\n"
        "    return http_request(req)\n",
        encoding="utf-8",
    )
    (comp / "raw_sock.py").write_text("import urllib.request\n", encoding="utf-8")
    send_inv = si.build_send_surface_inventory(tmp_path)
    assert "all_model_sends_gated" not in send_inv
    assert send_inv["all_model_post_sends_gated"] is False
    assert send_inv["all_http_callers_gated"] is False
    assert "rogue_post" in send_inv["ungated_post_callers"]
    assert "raw_sock" in send_inv["raw_transport_bypasses"]
