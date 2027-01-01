"""Kilo completion fold-6 permanent negative tests:
- #1 General session-credential relation via shared path_guards.is_credential_key_name (PHPSESSID, connect.sid, sess_id, JSESSIONID redacted; x-request-id, session_count, session_state, assistant, president pass)
- #2 Send inventory derives process_egress_callers (subprocess / os.system / os.popen) and sets all_egress_mechanisms_gated=False when present
- #3 Declared catalog aliases derived fail-closed (colliding aliases excluded, never suffix guessing)
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose import context_compaction as cc  # noqa: E402
from _compose import model_registry as mr  # noqa: E402
from _compose import path_guards as pg  # noqa: E402
from _compose import surface_inventory as si  # noqa: E402

LOCAL_EP = {"label": "local-qwen-coder", "kind": "local", "transport": "loopback_http", "may_train": False}
ALLOW_SEND = [{"decision": "allow", "tool": "model_send"}]


def test_shared_credential_key_classifier_and_tail_redaction() -> None:
    secret_vals = {
        "PHPSESSID": "phpSessSecret111",
        "connect.sid": "connectSidSecret222",
        "sess_id": "sessIdSecret333",
        "JSESSIONID": "jSessSecret444",
    }
    for k in secret_vals:
        assert pg.is_credential_key_name(k) is True, f"expected credential key: {k}"

    for benign in ("x-request-id", "session_count", "session_state", "session_duration", "assistant", "president"):
        assert pg.is_credential_key_name(benign) is False, f"false positive credential key: {benign}"

    turns = [
        {
            "role": "user",
            "content": "ok",
            "cookies": {
                **secret_vals,
                "x-request-id": "req-benign-1",
                "session_count": 4,
            },
        }
    ]
    res = cc.compact_history(
        turns,
        summary_payload={"goal": "run-1.", "constraints": "", "progress": "", "decisions": "", "next_steps": ""},
        keep_tail=1,
        endpoint="local-qwen-coder",
        endpoint_record=LOCAL_EP,
        permission_rules=ALLOW_SEND,
        bound_record_ids={"run-1"},
    )
    assert res["verdict"] == "partial"
    dump = str(res["verbatim_tail"])
    for sec in secret_vals.values():
        assert sec not in dump
    assert "req-benign-1" in dump


def test_send_inventory_names_subprocess_egress_callers() -> None:
    inv = si.build_send_surface_inventory(REPO_ROOT)
    assert inv["schema"] == "compose_core.send_surface_inventory/5"
    assert inv["all_egress_mechanisms_gated"] is False
    assert inv["process_egress_callers"], "expected subprocess callers inside _compose/"
    assert "subprocess" in inv["claim_scope"]
    assert "all_model_sends_gated" not in inv


def test_kilo_declared_catalog_aliases_exclude_collisions() -> None:
    payload = {
        "data": [
            {"id": "vendor/a-free", "isFree": True, "aliases": ["vendor/a-alias", "vendor/shared-alias"]},
            {"id": "vendor/b-free", "isFree": True, "aliases": ["vendor/shared-alias"]},
        ]
    }
    models = mr.filter_free_models(payload, gateway="kilo")
    by_id = {m["id"]: m for m in models}
    assert by_id["vendor/a-free"]["aliases"] == ["vendor/a-alias"]
    assert "aliases" not in by_id["vendor/b-free"]
