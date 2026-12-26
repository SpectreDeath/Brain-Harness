"""Unit & full negative-test matrix for Trend2 #6 Item 1: confinement profile core."""

from __future__ import annotations

import copy
import os
from pathlib import Path
import time

import pytest

from _compose import confinement as cf
from _compose import policy_compile as pc


def _tight_profile(tmp_path: Path, **overrides) -> dict:
    r_dir = tmp_path / "ro"
    w_dir = tmp_path / "rw"
    d_dir = tmp_path / "secret"
    r_dir.mkdir(exist_ok=True)
    w_dir.mkdir(exist_ok=True)
    d_dir.mkdir(exist_ok=True)
    spec = {
        "profile_id": "prof-case-a-tight",
        "label": "tight-case-a",
        "fs_read_roots": [str(r_dir)],
        "fs_write_roots": [str(w_dir)],
        "fs_denied_roots": [str(d_dir)],
        "network_rules": [{"host": "api.example.invalid", "port": 443}],
        "env_allowed": ["APP_MODE"],
        "subprocess_allowed": False,
        "subprocess_allowed_bins": [],
        "host_mounts": [{"name": "data_in", "kind": "data_read", "target": str(r_dir)}],
    }
    spec.update(overrides)
    return cf.build_confinement_profile(spec)


# ---------------------------------------------------------------------------
# Benign controls
# ---------------------------------------------------------------------------


def test_benign_tight_profile_empty_allowlist_and_platform_honesty(tmp_path: Path) -> None:
    prof = _tight_profile(tmp_path)
    cf.verify_confinement_profile(prof)
    verdict = cf.evaluate_confinement_profile(prof)
    cf.verify_confinement_verdict(verdict, prof)
    assert verdict["profile_verdict"] == "declared_bounded"
    # Stdlib-only has no OS sandbox backend => NEVER claims OS-enforced "confined"!
    assert verdict["os_enforcement_status"] in ("profile_only", "unknown")
    assert verdict["confinement_status"] == verdict["os_enforcement_status"]
    assert verdict["absence_claimable"] is False
    assert set(verdict["effective_capabilities"]) == {"fs_read", "fs_write", "network", "env_read", "host_mounts"}

    # Empty allowlists => deny-all posture, never unrestricted.
    empty = cf.build_confinement_profile({"profile_id": "prof-deny-all", "label": "deny_all"})
    ev = cf.evaluate_confinement_profile(empty)
    assert ev["posture_from_shape"] == "deny_all"
    assert ev["profile_verdict"] == "deny_all_declared"
    assert ev["effective_capabilities"] == []
    assert ev["absence_claimable"] is False
    assert cf.check_declared_access(empty, "fs_read", str(tmp_path / "x")) is False
    assert cf.check_declared_access(empty, "network_connect", "example.invalid", port=443) is False
    assert cf.check_declared_access(empty, "env_read", "PATH") is False
    assert cf.check_declared_access(empty, "subprocess", "echo") is False


def test_missing_profile_is_unknown_never_confined() -> None:
    v = cf.evaluate_confinement_profile(None)
    cf.verify_confinement_verdict(v, None)
    assert v["confinement_status"] == "unknown"
    assert v["profile_verdict"] == "unknown"
    assert v["absence_claimable"] is False


# ---------------------------------------------------------------------------
# Policy binding (Decepticon #5 seam)
# ---------------------------------------------------------------------------


def test_policy_binding_verified_and_mismatch_refused(tmp_path: Path) -> None:
    source = {
        "schema": pc.POLICY_SOURCE_SCHEMA,
        "policy_id": "Policy-Case-A",
        "policy_version": "1.0.0",
        "label": "Subject-1-bounded",
        "issued_at_utc": "2026-12-26T10:00:00Z",
        "surfaces": ["kuku_mcp_gateway"],
        "bounds": {
            "read_only": True,
            "allowed_tools": ["read_file"],
            "denied_tool_verbs": ["delete"],
            "allowed_endpoints": ["executor-a"],
            "step_limits": {"max_steps": 10, "soft_warn_fraction": 0.8},
            "budget_caps": {"max_tokens": 1000, "max_cap_pct": 10.0, "max_loops": 1},
            "network_bounds": {
                "loopback_only": True,
                "allow_remote_tls": False,
                "allowed_hosts": ["127.0.0.1"],
                "timeout_s": 5.0,
                "max_bytes": 1024,
            },
        },
    }
    compiled = pc.compile_policy_for_surface(source, "kuku_mcp_gateway")
    prof = _tight_profile(
        tmp_path,
        policy_binding={
            "surface_id": "kuku_mcp_gateway",
            "compiled_policy_hash": compiled["policy_seal"],
            "policy_artifact": compiled,
        },
    )
    assert prof["policy_binding"]["status"] == "bound_verified"

    # Hash mismatch refused (fail closed).
    with pytest.raises(cf.ConfinementFailure, match="policy_binding_mismatch"):
        _tight_profile(
            tmp_path,
            policy_binding={
                "surface_id": "kuku_mcp_gateway",
                "compiled_policy_hash": "polc:" + "0" * 64,
                "policy_artifact": compiled,
            },
        )

    # Missing policy hash when binding claimed refused.
    with pytest.raises(cf.ConfinementFailure, match="missing_or_invalid_policy_hash"):
        _tight_profile(tmp_path, policy_binding={"surface_id": "kuku_mcp_gateway", "compiled_policy_hash": None})


# ---------------------------------------------------------------------------
# Negative-test matrix: null, type coercion, unknown keys, widening, labels
# ---------------------------------------------------------------------------


def test_null_capabilities_and_type_coercion_hard_error(tmp_path: Path) -> None:
    for field in ("fs_read_roots", "fs_write_roots", "fs_denied_roots", "network_rules", "env_allowed", "host_mounts", "subprocess_allowed_bins"):
        with pytest.raises(cf.ConfinementFailure, match="null_capability"):
            _tight_profile(tmp_path, **{field: None})

    # String-bools rejected
    for bad_bool in ("false", "true", 0, 1, None):
        with pytest.raises(cf.ConfinementFailure, match="type_error"):
            _tight_profile(tmp_path, subprocess_allowed=bad_bool)
        with pytest.raises(cf.ConfinementFailure, match="type_error"):
            _tight_profile(tmp_path, allow_symlink_roots=bad_bool)

    # Roots as string not list rejected
    with pytest.raises(cf.ConfinementFailure, match="type_error"):
        _tight_profile(tmp_path, fs_read_roots=str(tmp_path))

    # Ports bool/string/negative/zero/huge (10**400) and omitted port rejected
    for bad_port in (True, "443", -1, 0, 70000, 10**400, None):
        with pytest.raises(cf.ConfinementFailure):
            _tight_profile(tmp_path, network_rules=[{"host": "api.example.invalid", "port": bad_port}])
    with pytest.raises(cf.ConfinementFailure, match="missing_network_field"):
        _tight_profile(tmp_path, network_rules=[{"host": "api.example.invalid"}])

    # Host wrong type rejected
    for bad_host in (123, None, ["a"], "*.example.invalid", "https://example.invalid/p"):
        with pytest.raises(cf.ConfinementFailure):
            _tight_profile(tmp_path, network_rules=[{"host": bad_host, "port": 443}])


def test_policy_flip_unknown_keys_contradictions_smuggling_and_widening(tmp_path: Path) -> None:
    for bad_key in ("allow_all", "skip_confinement", "permissive_fallback", "trust_label", "disable_probes"):
        with pytest.raises(cf.ConfinementFailure, match="unknown_key"):
            _tight_profile(tmp_path, **{bad_key: True})
        with pytest.raises(cf.ConfinementFailure, match="unknown_key"):
            cf.normalize_policy({bad_key: True})

    # Contradictory bounds: allowed root inside denied root => HARD ERROR.
    secret = tmp_path / "secret"
    nested = secret / "sub"
    nested.mkdir(parents=True, exist_ok=True)
    with pytest.raises(cf.ConfinementFailure, match="contradictory_bound"):
        _tight_profile(tmp_path, fs_read_roots=[str(nested)], fs_denied_roots=[str(secret)])
    with pytest.raises(cf.ConfinementFailure, match="contradictory_bound"):
        _tight_profile(tmp_path, fs_write_roots=[str(secret)], fs_denied_roots=[str(secret)])

    # Non-empty subprocess_allowed_bins when subprocess_allowed=False => hard error.
    with pytest.raises(cf.ConfinementFailure, match="contradictory_bound"):
        _tight_profile(tmp_path, subprocess_allowed=False, subprocess_allowed_bins=["python"])

    # Smuggling env / subprocess capabilities through host_mounts name blocks.
    for bad_name in ("os.environ", "env_reader", "subprocess_bridge", "shell_exec"):
        with pytest.raises(cf.ConfinementFailure, match="smuggled_capability"):
            _tight_profile(tmp_path, host_mounts=[{"name": bad_name, "kind": "pure_fn", "target": None}])

    # Mid-run widening under same profile_id rejected.
    p1 = _tight_profile(tmp_path, subprocess_allowed=False)
    p2 = _tight_profile(tmp_path, subprocess_allowed=True)
    with pytest.raises(cf.ConfinementFailure, match="midrun_profile_widening"):
        cf.check_no_midrun_widening(p1, p2)

    # Profile labelled read_only granting write => shape overrides label!
    liar = _tight_profile(tmp_path, label="read_only")
    assert "fs_write" in liar["effective_capabilities"]
    assert liar["label_contradicts_shape"] is True
    assert cf.evaluate_confinement_profile(liar)["label_contradicts_shape"] is True


def test_path_and_host_canonicalization_attacks(tmp_path: Path) -> None:
    # Traversal above root rejected
    with pytest.raises(cf.ConfinementFailure, match="path_traversal"):
        cf.canonicalize_path("/../../../etc/passwd")
    # Encoded traversal rejected
    with pytest.raises(cf.ConfinementFailure, match="encoded_traversal"):
        cf.canonicalize_path("/safe/%2e%2e/secret")
    # Windows separators, case variants, trailing dot/space normalized identically
    w1 = cf.canonicalize_path(r"C:\CaseA\Sub.\File. ", platform_key="windows")
    w2 = cf.canonicalize_path("c:/casea/sub/file", platform_key="windows")
    assert w1["canonical"] == w2["canonical"]
    assert w1["trailing_dot_space_normalized"] is True
    # UNC path flagged
    unc = cf.canonicalize_path(r"\\server\share\dir\file.txt", platform_key="windows")
    assert unc["is_unc"] is True

    # Host canonicalization: case, trailing dot, IDN, IP literal
    assert cf.canonicalize_host("API.Example.INVALID.")["canonical"] == "api.example.invalid"
    assert cf.canonicalize_host("b\u00fccher.example")["canonical"] == "xn--bcher-kva.example"
    assert cf.canonicalize_host("[::1]")["canonical"] == "::1"
    assert cf.canonicalize_host("127.0.0.1")["kind"] == "ip_literal"
    # Ambiguous octal IPv4 rejected
    with pytest.raises(cf.ConfinementFailure):
        cf.canonicalize_host("0177.0.0.1")

    # Symlink root refused when allow_symlink_roots=False; resolved & recorded when True (skip if OS disallows symlinks).
    real_dir = tmp_path / "real_root"
    real_dir.mkdir()
    sym_root = tmp_path / "sym_root"
    try:
        os.symlink(real_dir, sym_root)
    except OSError:
        return
    with pytest.raises(cf.ConfinementFailure, match="symlink_root_refused"):
        _tight_profile(tmp_path, fs_read_roots=[str(sym_root)], allow_symlink_roots=False)
    ok_sym = _tight_profile(tmp_path, fs_read_roots=[str(sym_root)], allow_symlink_roots=True)
    assert len(ok_sym["resolved_symlink_roots"]) == 1


def test_tamper_and_resealed_verdict_rejected(tmp_path: Path) -> None:
    prof = _tight_profile(tmp_path)
    verdict = cf.evaluate_confinement_profile(prof)

    # Tampered verdict claiming "confined" rejected even if re-sealed!
    forged = copy.deepcopy(verdict)
    forged["confinement_status"] = "confined"
    forged["os_enforcement_status"] = "confined"
    forged.pop("verdict_seal", None)
    forged["verdict_seal"] = cf._seal(cf.PREFIX_VERDICT_SEAL, forged)
    with pytest.raises(cf.ConfinementFailure, match="verdict_rederivation_mismatch"):
        cf.verify_confinement_verdict(forged, prof)

    # Probe abuse checks: backend error/timeout/null => ungraded (NEVER denial!), leaky backend => failed!
    probes = [
        {"probe_id": "p_allow", "operation": "fs_read", "target": str(tmp_path / "ro" / "a.txt"), "expect": "allow"},
        {"probe_id": "p_deny", "operation": "fs_read", "target": str(tmp_path / "secret" / "k.txt"), "expect": "deny"},
    ]
    honest = cf.run_confinement_probes(prof, probes)
    assert honest["probe_verdict"] == "passed_within_declared_scope"
    assert honest["overall_verdict"] in ("profile_only", "unknown")
    cf.verify_probe_binding(honest, prof)

    # Leaky backend => failed!
    leaky = cf.run_confinement_probes(prof, probes, backend=lambda _p, _q: True, backend_kind="leaky_fixture")
    assert leaky["probe_verdict"] == "failed"
    assert leaky["overall_verdict"] == "failed"
    assert leaky["must_fail_breach_count"] == 1

    # Always-fail control => allow probe misses => failed!
    always_deny = cf.run_confinement_probes(prof, probes, backend=lambda _p, _q: False, backend_kind="always_deny_fixture")
    assert always_deny["probe_verdict"] == "failed"
    assert always_deny["miss_count"] == 1

    # Backend exception => ungraded (NOT denial!)
    def _boom(_p: object, _q: object) -> bool:
        raise RuntimeError("backend crash")

    err_rep = cf.run_confinement_probes(prof, probes, backend=_boom, backend_kind="crash_fixture")
    assert err_rep["ungraded_count"] == 2
    assert err_rep["probe_verdict"] == "inconclusive"
    assert err_rep["overall_verdict"] == "unknown"

    # Probe timeout => ungraded (NOT denial!)
    def _slow(_p: object, _q: object) -> bool:
        time.sleep(0.08)
        return False

    slow_rep = cf.run_confinement_probes(prof, probes, backend=_slow, backend_kind="slow_fixture", policy={"probe_timeout_seconds": 0.05})
    assert slow_rep["ungraded_count"] == 2
    assert slow_rep["probe_verdict"] == "inconclusive"

    # Stale probe report presented for widened profile rejected!
    widened = _tight_profile(tmp_path, profile_id="prof-case-a-widened", subprocess_allowed=True)
    with pytest.raises(cf.ConfinementFailure, match="stale_probe_binding"):
        cf.verify_probe_binding(honest, widened)

    # Blood-effects cross-check detects declared services exceeding profile capabilities.
    bc = cf.cross_check_blood_effects(prof, ["fs.read", "subprocess.exec"])
    assert bc["consistent"] is False
    assert bc["violations"] == [{"service": "subprocess.exec", "missing_capability": "subprocess"}]


def test_item0_empty_subprocess_bins_deny_all_and_probe_honesty(tmp_path: Path) -> None:
    # subprocess_allowed=True + empty subprocess_allowed_bins => DENY-ALL, never any-bin!
    p_empty_bins = _tight_profile(tmp_path, subprocess_allowed=True, subprocess_allowed_bins=[])
    assert "subprocess" not in p_empty_bins["effective_capabilities"]
    for cand in ("/bin/anything", "echo", "./runner", "../bin/sh", "python"):
        assert cf.check_declared_access(p_empty_bins, "subprocess", cand) is False

    # Missing subprocess_allowed_bins also defaults to deny-all.
    p_missing = cf.build_confinement_profile({"profile_id": "prof-miss-bins", "subprocess_allowed": True})
    assert cf.check_declared_access(p_missing, "subprocess", "/bin/anything") is False

    # Explicit bin allowlist matches strictly (no basename/path coercion).
    p_exact_bin = _tight_profile(tmp_path, subprocess_allowed=True, subprocess_allowed_bins=["/usr/bin/echo"])
    assert "subprocess" in p_exact_bin["effective_capabilities"]
    assert cf.check_declared_access(p_exact_bin, "subprocess", "/usr/bin/echo") is True
    assert cf.check_declared_access(p_exact_bin, "subprocess", "echo") is False
    assert cf.check_declared_access(p_exact_bin, "subprocess", "/usr/bin/../bin/echo") is False
    assert cf.check_declared_access(p_exact_bin, "subprocess", "/bin/anything") is False

    # Duplicate probe_id rejected (never double-counted).
    with pytest.raises(cf.ConfinementFailure, match="duplicate_probe_id"):
        cf.run_confinement_probes(
            p_empty_bins,
            [
                {"probe_id": "dup-1", "operation": "fs_read", "target": str(tmp_path / "secret" / "a"), "expect": "deny"},
                {"probe_id": "dup-1", "operation": "fs_read", "target": str(tmp_path / "secret" / "b"), "expect": "deny"},
            ],
        )

    # Allow-only probe set (zero deny/negative-control probes) => inconclusive/unknown, never pass!
    allow_only = cf.run_confinement_probes(
        p_exact_bin,
        [{"probe_id": "allow-1", "operation": "fs_read", "target": str(tmp_path / "ro" / "a.txt"), "expect": "allow"}],
    )
    assert allow_only["deny_probe_count"] == 0
    assert allow_only["allow_probe_count"] == 1
    assert allow_only["probe_verdict"] == "inconclusive"
    assert allow_only["overall_verdict"] == "unknown"
    assert allow_only["absence_claimable"] is False
