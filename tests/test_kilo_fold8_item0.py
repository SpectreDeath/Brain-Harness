"""Kilo completion fold-8 Item 0 permanent negative tests:
- #1 Metadata pass must NOT defeat credential relation (secret_info, token_info, password_info, auth_info, credential_metadata, session_metadata_value -> True and redacted; token_count, secret_count, password_length, cookie_count, session_count, session_state, x-request-id -> False)
- #2 Persisted alias cache re-validated on consumption (poisoned cache containing paid/free real-id alias, router alias, or shared alias excluded fail-closed; safe cache alias still allowed)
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

LOCAL_EP = {"label": "local-qwen-coder", "kind": "local", "transport": "loopback_http", "may_train": False}
ALLOW_SEND = [{"decision": "allow", "tool": "model_send"}]


def test_metadata_pass_does_not_defeat_credential_relation() -> None:
    must_block = (
        "secret_info",
        "token_info",
        "password_info",
        "auth_info",
        "credential_metadata",
        "session_metadata_value",
        "secretInfo",
        "tokenMetadata",
    )
    for k in must_block:
        assert pg.is_credential_key_name(k) is True, f"regressed credential key: {k}"

    must_pass = (
        "token_count",
        "secret_count",
        "password_length",
        "cookie_count",
        "session_count",
        "session_state",
        "session_duration",
        "x-request-id",
    )
    for k in must_pass:
        assert pg.is_credential_key_name(k) is False, f"false positive scalar meta key: {k}"

    turns = [
        {
            "role": "user",
            "content": "ok",
            "meta": {k: f"RAW_{k}_VAL" for k in must_block},
            "cookie_count": 2,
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
    for k in must_block:
        assert f"RAW_{k}_VAL" not in dump


def test_poisoned_alias_cache_revalidated_fail_closed() -> None:
    poisoned_cache = {
        "all_catalog_ids": ["vendor/paid-real"],
        "models": [
            {
                "id": "vendor/free-a",
                "aliases": [
                    "vendor/safe-alias",
                    "vendor/safe-alias",
                    "vendor/shared-alias",
                    "vendor/paid-real",
                    "kilo-auto/free",
                    "openrouter/free",
                ],
            },
            {
                "id": "vendor/free-b",
                "aliases": ["vendor/shared-alias"],
            },
        ],
    }
    allowed = mr.discovered_allowed_ids(poisoned_cache)
    assert "vendor/free-a" in allowed
    assert "vendor/safe-alias" in allowed
    assert "vendor/shared-alias" not in allowed
    assert "vendor/paid-real" not in allowed
    assert "kilo-auto/free" not in allowed
    assert "openrouter/free" not in allowed
