"""Full negative-test matrix and benign controls for `_compose.policy_compile`."""

from __future__ import annotations

import copy
from decimal import Decimal
import json
from pathlib import Path
import sys
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose import policy_compile as pc  # noqa: E402
from _compose.io_guard import sha256_hex  # noqa: E402

AS_OF = "2026-12-26T12:00:00Z"


def _base_source(**overrides: Any) -> dict[str, Any]:
    src: dict[str, Any] = {
        "schema": pc.POLICY_SOURCE_SCHEMA,
        "policy_id": "Policy-Case-A",
        "policy_version": "1.0.0",
        "label": "Subject-1-bounded",
        "issued_at_utc": "2026-12-26T11:00:00Z",
        "surfaces": ["kuku_mcp_gateway", "model_gateway"],
        "bounds": {
            "read_only": True,
            "allowed_tools": ["kuku_screen_view", "getScreenInfo", "listDevices"],
            "denied_tool_verbs": ["delete", "exec", "write"],
            "allowed_endpoints": ["executor-a", "local-loop-a"],
            "step_limits": {"max_steps": 20, "soft_warn_fraction": 0.8},
            "budget_caps": {"max_tokens": 8192, "max_cap_pct": 10.0, "max_loops": 2},
            "network_bounds": {
                "loopback_only": True,
                "allow_remote_tls": False,
                "allowed_hosts": ["127.0.0.1", "localhost"],
                "timeout_s": 5.0,
                "max_bytes": 1048576,
            },
        },
    }
    src.update(overrides)
    return src


def _reseal_artifact(artifact: dict[str, Any]) -> dict[str, Any]:
    """Helper simulating an attacker recomputing canonical_hash, policy_seal, and record_seal."""
    art = copy.deepcopy(artifact)
    c_hash = sha256_hex(pc.canonical_policy_json(art["canonical_payload"]))
    art["canonical_hash"] = c_hash
    art["policy_seal"] = pc.POLICY_SEAL_PREFIX + c_hash
    body = {k: v for k, v in art.items() if k != "record_seal"}
    art["record_seal"] = pc.POLICY_RECORD_SEAL_PREFIX + sha256_hex(pc.canonical_policy_json(body))
    return art


def _reseal_drift_report(report: dict[str, Any]) -> dict[str, Any]:
    rep = copy.deepcopy(report)
    body = {k: v for k, v in rep.items() if k != "report_seal"}
    rep["report_seal"] = pc.POLICY_DRIFT_SEAL_PREFIX + sha256_hex(pc.canonical_policy_json(body))
    return rep


# ---------------------------------------------------------------------------
# 1. Missing / empty / null at every level
# ---------------------------------------------------------------------------
def test_missing_empty_null_sources_and_bounds() -> None:
    for bad in (None, {}, [], "source", 123, True):
        with pytest.raises(pc.PolicyCompileFailure):
            pc.validate_policy_source(bad)

    src_no_bounds = _base_source()
    del src_no_bounds["bounds"]
    with pytest.raises(pc.PolicyCompileFailure):
        pc.validate_policy_source(src_no_bounds)

    for bad_bounds in (None, {}, []):
        with pytest.raises(pc.PolicyCompileFailure):
            pc.validate_policy_source(_base_source(bounds=bad_bounds))

    for kind in sorted(pc.COVERED_BOUND_KINDS):
        s = _base_source()
        s["bounds"][kind] = None
        with pytest.raises(pc.PolicyCompileFailure):
            pc.validate_policy_source(s)

    # Null sub-fields inside nested bounds are rejected (never absent-and-weaker).
    for nest, sub in (
        ("step_limits", "max_steps"),
        ("step_limits", "soft_warn_fraction"),
        ("budget_caps", "max_tokens"),
        ("budget_caps", "max_cap_pct"),
        ("budget_caps", "max_loops"),
        ("network_bounds", "loopback_only"),
        ("network_bounds", "allow_remote_tls"),
        ("network_bounds", "allowed_hosts"),
        ("network_bounds", "timeout_s"),
        ("network_bounds", "max_bytes"),
    ):
        s = _base_source()
        s["bounds"][nest][sub] = None
        with pytest.raises(pc.PolicyCompileFailure):
            pc.validate_policy_source(s)

    # Missing/empty surfaces rejected.
    for bad_s in (None, [], "kuku_mcp_gateway"):
        with pytest.raises(pc.PolicyCompileFailure):
            pc.validate_policy_source(_base_source(surfaces=bad_s))

    # Missing required surface bounds rejected.
    s_no_al = _base_source()
    del s_no_al["bounds"]["allowed_tools"]
    with pytest.raises(pc.PolicyCompileFailure):
        pc.validate_policy_source(s_no_al)

    s_no_ro = _base_source()
    del s_no_ro["bounds"]["read_only"]
    with pytest.raises(pc.PolicyCompileFailure):
        pc.validate_policy_source(s_no_ro)

    s_no_ep = _base_source()
    del s_no_ep["bounds"]["allowed_endpoints"]
    with pytest.raises(pc.PolicyCompileFailure):
        pc.validate_policy_source(s_no_ep)

    s_no_sl = _base_source(surfaces=["step_budget_governor"])
    del s_no_sl["bounds"]["step_limits"]
    with pytest.raises(pc.PolicyCompileFailure):
        pc.validate_policy_source(s_no_sl)


def test_missing_artifact_and_missing_hash_fail_closed() -> None:
    src = _base_source()
    for bad_art in (None, {}, [], "artifact"):
        with pytest.raises(pc.PolicyCompileFailure):
            pc.verify_compiled_policy(bad_art, expected_surface_id="kuku_mcp_gateway", policy_source=src)

    art = pc.compile_policy_for_surface(src, "kuku_mcp_gateway")
    for missing_hash in (None, "", "   "):
        bad = copy.deepcopy(art)
        bad["canonical_hash"] = missing_hash
        with pytest.raises(pc.PolicyCompileFailure):
            pc.verify_compiled_policy(bad, expected_surface_id="kuku_mcp_gateway")

    # Drift check reports missing artifact as unknown, absence_claimable=False, fail_closed=True.
    drift = pc.detect_policy_drift(src, {"kuku_mcp_gateway": art}, as_of_utc=AS_OF)
    assert drift["surfaces"]["kuku_mcp_gateway"]["policy_status"] == "match"
    assert drift["surfaces"]["model_gateway"]["policy_status"] == "unknown"
    assert drift["surfaces"]["model_gateway"]["absence_claimable"] is False
    assert drift["surfaces"]["model_gateway"]["fail_closed"] is True
    assert drift["policy_consistent"] is False
    assert drift["fleet_status"] == "partial"
    assert drift["absence_claimable"] is False


def test_empty_allowlists_compile_to_deny_all_never_allow_all() -> None:
    src = _base_source(label="strict_policy")
    src["bounds"]["allowed_tools"] = []
    src["bounds"]["allowed_endpoints"] = []
    src["bounds"]["read_only"] = False  # Even when read_only=False, empty allowlist => deny_all!
    bundle = pc.compile_policy_bundle(src)
    for sid in ("kuku_mcp_gateway", "model_gateway"):
        posture = bundle[sid]["canonical_payload"]["effective_posture"]
        assert posture["deny_all"] is True
        assert posture["posture_verdict"] == "deny_all"


# ---------------------------------------------------------------------------
# 2. Canonicalization attacks
# ---------------------------------------------------------------------------
def test_duplicate_json_keys_rejected_not_last_wins() -> None:
    raw = '{"policy_id":"P1","policy_version":"1","policy_id":"P2"}'
    with pytest.raises(pc.PolicyCompileFailure) as exc:
        pc.strict_parse_policy_json(raw)
    assert exc.value.failure_kind == "conflict"


def test_key_order_and_list_order_shuffles_produce_identical_hash() -> None:
    src_a = _base_source()
    src_b: dict[str, Any] = {
        "bounds": {
            "network_bounds": {
                "max_bytes": 1048576,
                "timeout_s": 5.0,
                "allowed_hosts": ["localhost", "127.0.0.1"],
                "allow_remote_tls": False,
                "loopback_only": True,
            },
            "budget_caps": {"max_loops": 2, "max_cap_pct": 10.0, "max_tokens": 8192},
            "step_limits": {"soft_warn_fraction": 0.8, "max_steps": 20},
            "allowed_endpoints": ["local-loop-a", "executor-a"],
            "denied_tool_verbs": ["write", "exec", "delete"],
            "allowed_tools": ["listDevices", "kuku_screen_view", "getScreenInfo"],
            "read_only": True,
        },
        "surfaces": ["model_gateway", "kuku_mcp_gateway"],
        "issued_at_utc": "2026-12-26T11:00:00Z",
        "label": "Subject-1-bounded",
        "policy_version": "1.0.0",
        "policy_id": "Policy-Case-A",
        "schema": pc.POLICY_SOURCE_SCHEMA,
    }
    b_a = pc.compile_policy_bundle(src_a)
    b_b = pc.compile_policy_bundle(src_b)
    for sid in ("kuku_mcp_gateway", "model_gateway"):
        assert b_a[sid]["canonical_hash"] == b_b[sid]["canonical_hash"]
        assert pc.canonical_policy_json(b_a[sid]) == pc.canonical_policy_json(b_b[sid])


@pytest.mark.parametrize(
    "dup_list",
    [
        ["kuku_screen_view", "kuku_screen_view"],
        ["Write_File", "writeFile"],
        ["write_file", "WRITEFILE"],
        ["get_screen_info", "getScreenInfo"],
    ],
)
def test_duplicate_and_colliding_tool_entries_rejected(dup_list: list[str]) -> None:
    src = _base_source()
    src["bounds"]["allowed_tools"] = dup_list
    with pytest.raises(pc.PolicyCompileFailure) as exc:
        pc.validate_policy_source(src)
    assert exc.value.failure_kind == "conflict"


@pytest.mark.parametrize(
    "bad_ident",
    [
        "write\u200b_file",     # zero-width space
        "\ufeffread_screen",    # BOM / ZWNBSP
        "read\u202e_screen",    # BiDi override
        "wr\u0456te_file",      # Cyrillic homoglyph 'і'
        "r\u03bfad_screen",     # Greek homoglyph 'ο'
        "\uff37rite_file",      # fullwidth W
        "tool\x00name",         # NUL control char
    ],
)
def test_unicode_homoglyph_and_zero_width_rejected_in_identifiers(bad_ident: str) -> None:
    src_t = _base_source()
    src_t["bounds"]["allowed_tools"] = [bad_ident]
    with pytest.raises(pc.PolicyCompileFailure):
        pc.validate_policy_source(src_t)

    src_v = _base_source()
    src_v["bounds"]["denied_tool_verbs"] = [bad_ident]
    with pytest.raises(pc.PolicyCompileFailure):
        pc.validate_policy_source(src_v)

    src_e = _base_source()
    src_e["bounds"]["allowed_endpoints"] = [bad_ident]
    with pytest.raises(pc.PolicyCompileFailure):
        pc.validate_policy_source(src_e)

    src_h = _base_source()
    src_h["bounds"]["network_bounds"]["allowed_hosts"] = [bad_ident]
    with pytest.raises(pc.PolicyCompileFailure):
        pc.validate_policy_source(src_h)


def test_unicode_nfc_metadata_normalization_identical_hash() -> None:
    src_nfc = _base_source(label="caf\u00e9-case")
    src_nfd = _base_source(label="cafe\u0301-case")
    assert pc.compile_policy_for_surface(src_nfc, "kuku_mcp_gateway")["canonical_hash"] == (
        pc.compile_policy_for_surface(src_nfd, "kuku_mcp_gateway")["canonical_hash"]
    )


def test_case_variants_canonicalized_and_caught_as_mutating_or_denied() -> None:
    for variant in ("Write_File", "writeFile", "WRITEFILE", "write_file", "kuku_writeFile"):
        assert pc.is_mutating_tool_name(variant) is True
        assert pc.is_tool_denied_by_verbs(variant, ["write"]) is True
    for variant in ("Write_File", "writeFile", "WRITEFILE", "write_file"):
        assert pc.is_tool_denied_by_verbs(variant, ["writeFile"]) is True
    for benign in ("kuku_screen_view", "getScreenInfo", "listDevices", "frobnicate"):
        assert pc.is_mutating_tool_name(benign) is False


def test_number_forms_nonfinite_huge_and_bool_as_int() -> None:
    # Decimal fields normalize 1 / 1.0 / 1e0 identically.
    s1 = pc.strict_parse_policy_json(json.dumps(_base_source()))
    s1["bounds"]["network_bounds"]["timeout_s"] = 1
    s2 = _base_source()
    s2["bounds"]["network_bounds"]["timeout_s"] = 1.0
    s3 = pc.strict_parse_policy_json(
        json.dumps(_base_source()).replace('"timeout_s": 5.0', '"timeout_s": 1e0')
    )
    h1 = pc.compile_policy_for_surface(s1, "kuku_mcp_gateway")["canonical_hash"]
    h2 = pc.compile_policy_for_surface(s2, "kuku_mcp_gateway")["canonical_hash"]
    h3 = pc.compile_policy_for_surface(s3, "kuku_mcp_gateway")["canonical_hash"]
    assert h1 == h2 == h3

    # String "1" rejected on decimal and int fields.
    s_str = _base_source()
    s_str["bounds"]["network_bounds"]["timeout_s"] = "1"
    with pytest.raises(pc.PolicyCompileFailure):
        pc.validate_policy_source(s_str)

    # Strict integer fields reject 1.0, 1e0 (Decimal), "1", True, False.
    for bad_int in (1.0, Decimal("1.0"), Decimal("1e0"), "1", True, False, None):
        s_i = _base_source()
        s_i["bounds"]["step_limits"]["max_steps"] = bad_int
        with pytest.raises(pc.PolicyCompileFailure):
            pc.validate_policy_source(s_i)

        s_t = _base_source()
        s_t["bounds"]["budget_caps"]["max_tokens"] = bad_int
        with pytest.raises(pc.PolicyCompileFailure):
            pc.validate_policy_source(s_t)

    # NaN / Infinity / -Infinity rejected in JSON and dicts.
    for tok in ("NaN", "Infinity", "-Infinity"):
        with pytest.raises(pc.PolicyCompileFailure):
            pc.strict_parse_policy_json(f'{{"x": {tok}}}')
    for bad_f in (float("nan"), float("inf"), float("-inf")):
        s_f = _base_source()
        s_f["bounds"]["network_bounds"]["timeout_s"] = bad_f
        with pytest.raises(pc.PolicyCompileFailure):
            pc.validate_policy_source(s_f)

    # Huge numbers (10**400) rejected in JSON and dicts.
    with pytest.raises(pc.PolicyCompileFailure):
        pc.strict_parse_policy_json(f'{{"x": {10**400}}}')
    with pytest.raises(pc.PolicyCompileFailure):
        pc.strict_parse_policy_json('{"x": 1e400}')
    s_huge = _base_source()
    s_huge["bounds"]["step_limits"]["max_steps"] = 10**400
    with pytest.raises(pc.PolicyCompileFailure):
        pc.validate_policy_source(s_huge)


# ---------------------------------------------------------------------------
# 3. Type coercion
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("bad_bool", ["false", "true", "False", "True", "0", "1", 0, 1, None, []])
def test_string_and_non_bool_coercion_rejected(bad_bool: Any) -> None:
    s1 = _base_source()
    s1["bounds"]["read_only"] = bad_bool
    with pytest.raises(pc.PolicyCompileFailure):
        pc.validate_policy_source(s1)

    s2 = _base_source()
    s2["bounds"]["network_bounds"]["loopback_only"] = bad_bool
    with pytest.raises(pc.PolicyCompileFailure):
        pc.validate_policy_source(s2)

    s3 = _base_source()
    s3["bounds"]["network_bounds"]["allow_remote_tls"] = bad_bool
    with pytest.raises(pc.PolicyCompileFailure):
        pc.validate_policy_source(s3)


def test_wrong_types_at_every_bound_kind() -> None:
    bad_cases = [
        ("allowed_tools", "kuku_screen_view"),
        ("allowed_tools", {"kuku_screen_view": True}),
        ("allowed_tools", [123]),
        ("denied_tool_verbs", "delete"),
        ("allowed_endpoints", "executor-a"),
        ("step_limits", 20),
        ("step_limits", []),
        ("budget_caps", "8192"),
        ("network_bounds", "localhost"),
        ("network_bounds", {"loopback_only": True, "allow_remote_tls": True}),
    ]
    for kind, val in bad_cases:
        s = _base_source()
        s["bounds"][kind] = val
        with pytest.raises(pc.PolicyCompileFailure):
            pc.validate_policy_source(s)


# ---------------------------------------------------------------------------
# 4. Policy flip & unknown keys
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("bad_key", ["allow_drift", "skip_verify", "permissive", "allow_all", "strict", "bypass"])
def test_policy_flip_unknown_keys_blocked_at_every_level(bad_key: str) -> None:
    s_root = _base_source(**{bad_key: True})
    with pytest.raises(pc.PolicyCompileFailure):
        pc.compile_policy_for_surface(s_root, "kuku_mcp_gateway")

    s_b = _base_source()
    s_b["bounds"][bad_key] = True
    with pytest.raises(pc.PolicyCompileFailure):
        pc.compile_policy_for_surface(s_b, "kuku_mcp_gateway")

    s_nb = _base_source()
    s_nb["bounds"]["network_bounds"][bad_key] = True
    with pytest.raises(pc.PolicyCompileFailure):
        pc.compile_policy_for_surface(s_nb, "kuku_mcp_gateway")

    art = pc.compile_policy_for_surface(_base_source(), "kuku_mcp_gateway")
    art[bad_key] = True
    with pytest.raises(pc.PolicyCompileFailure):
        pc.verify_compiled_policy(art, expected_surface_id="kuku_mcp_gateway")


def test_surface_local_override_widening_detected_as_drift() -> None:
    src = _base_source()
    art_k = pc.compile_policy_for_surface(src, "kuku_mcp_gateway")
    art_m = pc.compile_policy_for_surface(src, "model_gateway")
    drift = pc.detect_policy_drift(
        src,
        {"kuku_mcp_gateway": art_k, "model_gateway": art_m},
        surface_configs={
            "kuku_mcp_gateway": {"read_only": False, "allowed_tools": ["kuku_screen_view", "extra_tool"]},
            "model_gateway": {"allowlist": ["executor-a", "unauthorized-frontier"]},
        },
        as_of_utc=AS_OF,
    )
    assert drift["policy_consistent"] is False
    assert drift["surfaces"]["kuku_mcp_gateway"]["policy_status"] == "drift"
    assert "surface_override_widens_read_only" in drift["surfaces"]["kuku_mcp_gateway"]["reasons"]
    assert "surface_override_widens_allowed_tools" in drift["surfaces"]["kuku_mcp_gateway"]["reasons"]
    assert drift["surfaces"]["model_gateway"]["policy_status"] == "drift"
    assert "surface_override_widens_allowed_endpoints" in drift["surfaces"]["model_gateway"]["reasons"]


# ---------------------------------------------------------------------------
# 5. Hash attacks
# ---------------------------------------------------------------------------
def test_cross_surface_truncated_uppercase_and_noncanonical_hash_attacks() -> None:
    src = _base_source()
    art_k = pc.compile_policy_for_surface(src, "kuku_mcp_gateway")
    art_m = pc.compile_policy_for_surface(src, "model_gateway")

    # Surface A artifact/hash cannot verify on Surface B.
    with pytest.raises(pc.PolicyCompileFailure):
        pc.verify_compiled_policy(art_k, expected_surface_id="model_gateway", policy_source=src)
    with pytest.raises(pc.PolicyCompileFailure):
        pc.verify_compiled_policy(
            art_m,
            expected_surface_id="model_gateway",
            expected_policy_hash=art_k["canonical_hash"],
        )

    # Truncated/prefix hash rejected.
    with pytest.raises(pc.PolicyCompileFailure):
        pc.verify_compiled_policy(
            art_k,
            expected_surface_id="kuku_mcp_gateway",
            expected_policy_hash=art_k["canonical_hash"][:16],
        )

    # Uppercase hex hash rejected.
    with pytest.raises(pc.PolicyCompileFailure):
        pc.verify_compiled_policy(
            art_k,
            expected_surface_id="kuku_mcp_gateway",
            expected_policy_hash=art_k["canonical_hash"].upper(),
        )
    art_upper = copy.deepcopy(art_k)
    art_upper["canonical_hash"] = art_k["canonical_hash"].upper()
    art_upper["policy_seal"] = pc.POLICY_SEAL_PREFIX + art_upper["canonical_hash"]
    with pytest.raises(pc.PolicyCompileFailure):
        pc.verify_compiled_policy(art_upper, expected_surface_id="kuku_mcp_gateway")

    # Hash of non-canonical (pretty-printed) JSON rejected.
    non_canon_hash = sha256_hex(json.dumps(art_k["canonical_payload"], indent=2))
    art_nc = copy.deepcopy(art_k)
    art_nc["canonical_hash"] = non_canon_hash
    art_nc["policy_seal"] = pc.POLICY_SEAL_PREFIX + non_canon_hash
    body = {k: v for k, v in art_nc.items() if k != "record_seal"}
    art_nc["record_seal"] = pc.POLICY_RECORD_SEAL_PREFIX + sha256_hex(pc.canonical_policy_json(body))
    with pytest.raises(pc.PolicyCompileFailure):
        pc.verify_compiled_policy(art_nc, expected_surface_id="kuku_mcp_gateway")


def test_resealed_widened_artifact_and_forged_drift_report_rejected() -> None:
    src = _base_source()
    art_k = pc.compile_policy_for_surface(src, "kuku_mcp_gateway")

    # Re-seal artifact with widened allowlist while source stays unchanged.
    forged = copy.deepcopy(art_k)
    forged["canonical_payload"]["surface_bounds"]["allowed_tools"] = [
        "get_screen_info",
        "kuku_screen_view",
        "list_devices",
        "secret_dump",
    ]
    forged["canonical_payload"]["effective_posture"]["effective_allowed_tools"] = [
        "get_screen_info",
        "kuku_screen_view",
        "list_devices",
        "secret_dump",
    ]
    forged = _reseal_artifact(forged)
    # Must pass standalone self-check only if posture valid, and MUST fail against unchanged source!
    with pytest.raises(pc.PolicyCompileFailure) as exc:
        pc.verify_compiled_policy(forged, expected_surface_id="kuku_mcp_gateway", policy_source=src)
    assert exc.value.failure_kind == "integrity"

    # Drift report claiming match=True / policy_consistent=True contrary to re-derivation rejected (even re-sealed!).
    real_drift = pc.detect_policy_drift(src, {"kuku_mcp_gateway": forged, "model_gateway": None}, as_of_utc=AS_OF)
    assert real_drift["policy_consistent"] is False
    forged_report = copy.deepcopy(real_drift)
    forged_report["policy_consistent"] = True
    forged_report["fleet_status"] = "consistent"
    forged_report["surfaces"]["kuku_mcp_gateway"]["policy_status"] = "match"
    forged_report["surfaces"]["kuku_mcp_gateway"]["match"] = True
    forged_report = _reseal_drift_report(forged_report)
    with pytest.raises(pc.PolicyCompileFailure) as exc_rep:
        pc.verify_policy_drift_report(
            forged_report,
            policy_source=src,
            installed_artifacts={"kuku_mcp_gateway": forged, "model_gateway": None},
            as_of_utc=AS_OF,
        )
    assert exc_rep.value.failure_kind == "integrity"


# ---------------------------------------------------------------------------
# 6. Drift abuse
# ---------------------------------------------------------------------------
def test_stale_future_asof_and_partial_compile_drift() -> None:
    src = _base_source(issued_at_utc="2026-12-26T11:00:00Z")
    # Compiling with timestamp older than source is refused outright.
    with pytest.raises(pc.PolicyCompileFailure):
        pc.compile_policy_for_surface(src, "kuku_mcp_gateway", compiled_at_utc="2026-12-26T10:00:00Z")

    # Future-dated compile record rejected when verified at earlier as_of_utc.
    art_future = pc.compile_policy_for_surface(src, "kuku_mcp_gateway", compiled_at_utc="2026-12-26T13:00:00Z")
    with pytest.raises(pc.PolicyCompileFailure) as exc_fut:
        pc.verify_compiled_policy(
            art_future,
            expected_surface_id="kuku_mcp_gateway",
            policy_source=src,
            as_of_utc="2026-12-26T12:00:00Z",
        )
    assert exc_fut.value.integrity_check == "future_dated_compile_record"

    # Source edited after compile -> stale compile / drift on both; as_of manipulation cannot hide it.
    old_bundle = pc.compile_policy_bundle(src, compiled_at_utc="2026-12-26T11:00:00Z")
    new_src = _base_source(issued_at_utc="2026-12-26T11:30:00Z")
    new_src["bounds"]["allowed_tools"] = ["kuku_screen_view"]
    drift_both = pc.detect_policy_drift(new_src, old_bundle, as_of_utc="2026-12-26T12:00:00Z")
    assert drift_both["policy_consistent"] is False
    assert drift_both["counts"]["drift_count"] == 2
    assert drift_both["counts"]["match_count"] == 0

    # Partial compile: one surface updated, other stale -> fleet claim blocked, per-surface honest.
    new_k = pc.compile_policy_for_surface(new_src, "kuku_mcp_gateway", compiled_at_utc="2026-12-26T11:35:00Z")
    partial_drift = pc.detect_policy_drift(
        new_src,
        {"kuku_mcp_gateway": new_k, "model_gateway": old_bundle["model_gateway"]},
        as_of_utc="2026-12-26T12:00:00Z",
    )
    assert partial_drift["policy_consistent"] is False
    assert partial_drift["fleet_status"] == "drift"
    assert partial_drift["counts"] == {
        "surface_count": 2,
        "match_count": 1,
        "drift_count": 1,
        "unknown_count": 0,
    }
    assert partial_drift["surfaces"]["kuku_mcp_gateway"]["policy_status"] == "match"
    assert partial_drift["surfaces"]["model_gateway"]["policy_status"] == "drift"


# ---------------------------------------------------------------------------
# 7. Label trust & bound kind case variants
# ---------------------------------------------------------------------------
def test_label_trust_shape_over_label_and_bound_kind_case_variants() -> None:
    permissive_src = _base_source(label="read_only_strict_safe")
    permissive_src["bounds"]["read_only"] = False
    permissive_src["bounds"]["allowed_tools"] = ["kuku_screen_view", "write_file"]
    permissive_src["bounds"]["denied_tool_verbs"] = []
    art = pc.compile_policy_for_surface(permissive_src, "kuku_mcp_gateway")
    posture = art["canonical_payload"]["effective_posture"]
    assert posture["write_permitting"] is True
    assert posture["posture_verdict"] == "write_permitting"
    assert posture["label_contradicts_shape"] is True
    assert posture["label_shape_warnings"]

    # Bound kind case variants rejected, never silently dropped.
    for bad_key in ("Allowed_Tools", "READ_ONLY", "Step_Limits", "Network_Bounds"):
        s = _base_source()
        s["bounds"][bad_key] = True
        with pytest.raises(pc.PolicyCompileFailure):
            pc.validate_policy_source(s)


# ---------------------------------------------------------------------------
# 8. Benign controls
# ---------------------------------------------------------------------------
def test_benign_controls_determinism_and_surface_separation() -> None:
    src = _base_source()
    art_1 = pc.compile_policy_for_surface(src, "kuku_mcp_gateway")
    art_2 = pc.compile_policy_for_surface(src, "kuku_mcp_gateway")
    assert pc.canonical_policy_json(art_1) == pc.canonical_policy_json(art_2)
    assert art_1["canonical_hash"] == art_2["canonical_hash"]

    # Genuinely different bound -> different hash.
    src_diff = _base_source()
    src_diff["bounds"]["allowed_tools"] = ["kuku_screen_view"]
    art_diff = pc.compile_policy_for_surface(src_diff, "kuku_mcp_gateway")
    assert art_diff["canonical_hash"] != art_1["canonical_hash"]

    # Same source compiled for two surfaces -> different hashes, both verify match.
    art_m = pc.compile_policy_for_surface(src, "model_gateway")
    assert art_m["canonical_hash"] != art_1["canonical_hash"]
    v_k = pc.verify_compiled_policy(art_1, expected_surface_id="kuku_mcp_gateway", policy_source=src, as_of_utc=AS_OF)
    v_m = pc.verify_compiled_policy(art_m, expected_surface_id="model_gateway", policy_source=src, as_of_utc=AS_OF)
    assert v_k["verified"] is True and v_k["policy_status"] == "match" and v_k["absence_claimable"] is False
    assert v_m["verified"] is True and v_m["policy_status"] == "match" and v_m["absence_claimable"] is False

    drift = pc.detect_policy_drift(src, {"kuku_mcp_gateway": art_1, "model_gateway": art_m}, as_of_utc=AS_OF)
    assert drift["policy_consistent"] is True
    assert drift["fleet_status"] == "consistent"
    assert drift["absence_claimable"] is False
    pc.verify_policy_drift_report(
        drift,
        policy_source=src,
        installed_artifacts={"kuku_mcp_gateway": art_1, "model_gateway": art_m},
        as_of_utc=AS_OF,
    )


def test_card_parity_and_policy_compile_limitations_declared() -> None:
    local_card = (REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_bytes()
    mirror_card = (REPO_ROOT / "cards" / "harness-runtime-governor.md").read_bytes()
    assert local_card == mirror_card
    txt = local_card.decode("utf-8")
    for required in (
        "Policy compile & canonical hash scope (`policy_compile`)",
        "allowed_tools",
        "denied_tool_verbs",
        "allowed_endpoints",
        "read_only",
        "step_limits",
        "budget_caps",
        "network_bounds",
        "absence_claimable",
        "tamper-evidence",
        "source provenance is out of scope",
        "kuku_mcp_gateway",
        "model_gateway",
        "step_budget_governor",
        "destructive_guard",
    ):
        assert required in txt, f"Missing required CARD limitation phrase: {required!r}"
