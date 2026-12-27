"""Core unit tests & full negative-test matrix for t3os #6 listening-port exposure audit."""

from __future__ import annotations

import copy
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import port_exposure_audit as pe  # noqa: E402

AS_OF = "2026-12-27T12:00:00Z"
T_OK = "2026-12-27T11:50:00Z"
T_STALE = "2026-12-20T00:00:00Z"
FUTURE_AS_OF = "2099-01-01T00:00:00Z"


def _lis(
    listener_id: str = "ls-1",
    port: int = 17581,
    bind_address: str = "127.0.0.1",
    owner_label: str = "svc-a1",
    declared_intent: str = "loopback_only_service",
    published_via: str = "host",
    is_control_plane: bool = False,
    recorded_at_utc: str = T_OK,
    **extra: object,
) -> dict:
    kw: dict[str, object] = {
        "listener_id": listener_id,
        "node_id": "node-a1",
        "port": port,
        "bind_address": bind_address,
        "owner_label": owner_label,
        "declared_intent": declared_intent,
        "published_via": published_via,
        "is_control_plane": is_control_plane,
        "recorded_at_utc": recorded_at_utc,
    }
    kw.update(extra)
    return pe.build_listener_record(**kw)  # type: ignore[arg-type]


def _inv(
    entry_id: str = "in-1",
    port: int = 17581,
    expected_bind_shape: str = "loopback",
    owner_label: str = "svc-a1",
    declared_intent: str = "loopback_only_service",
    is_control_plane: bool = False,
    **extra: object,
) -> dict:
    kw: dict[str, object] = {
        "entry_id": entry_id,
        "node_id": "node-a1",
        "port": port,
        "expected_bind_shape": expected_bind_shape,
        "owner_label": owner_label,
        "declared_intent": declared_intent,
        "is_control_plane": is_control_plane,
    }
    kw.update(extra)
    return pe.build_inventory_entry(**kw)  # type: ignore[arg-type]


def _fw(
    firewall_id: str = "fw-1",
    mode: str = "deny_all_except_allowlist",
    trusts_lan: bool = False,
    covers_container_published: bool = True,
    covered_ports: list[int] | None = None,
    public_allowlist: list[int] | None = None,
    recorded_at_utc: str = T_OK,
    **extra: object,
) -> dict:
    kw: dict[str, object] = {
        "firewall_id": firewall_id,
        "node_id": "node-a1",
        "mode": mode,
        "trusts_lan": trusts_lan,
        "covers_container_published": covers_container_published,
        "covered_ports": covered_ports if covered_ports is not None else [],
        "public_allowlist": public_allowlist if public_allowlist is not None else [],
        "recorded_at_utc": recorded_at_utc,
    }
    kw.update(extra)
    return pe.build_firewall_record(**kw)  # type: ignore[arg-type]


def test_bind_shape_classification_and_ipv4_mapped() -> None:
    assert pe.classify_bind_shape("127.0.0.1") == "loopback"
    assert pe.classify_bind_shape("::1") == "loopback"
    assert pe.classify_bind_shape("localhost") == "loopback"
    assert pe.classify_bind_shape("::ffff:127.0.0.1") == "loopback"
    assert pe.classify_bind_shape("0.0.0.0") == "all_addresses"
    assert pe.classify_bind_shape("::") == "all_addresses"
    assert pe.classify_bind_shape("[::]") == "all_addresses"
    assert pe.classify_bind_shape("::ffff:0.0.0.0") == "all_addresses"
    assert pe.classify_bind_shape("*") == "all_addresses"
    assert pe.classify_bind_shape("192.168.1.25") == "lan"
    assert pe.classify_bind_shape("10.0.0.5") == "lan"
    assert pe.classify_bind_shape("172.16.4.2") == "lan"
    assert pe.classify_bind_shape("::ffff:192.168.1.25") == "lan"
    assert pe.classify_bind_shape("100.64.10.2") == "tailnet"
    assert pe.classify_bind_shape("fd7a:115c:a1e0::1") == "tailnet"
    assert pe.classify_bind_shape("198.51.100.10") == "public"
    assert pe.classify_bind_shape("not-an-ip") == "unknown"
    assert pe.classify_bind_shape("") == "unknown"
    assert pe.classify_bind_shape(None) == "unknown"


def test_benign_loopback_allowlisted_shuffled_and_floors() -> None:
    l1 = _lis("ls-mcp", 17581, "127.0.0.1", "svc-mcp", "loopback_only_gateway", is_control_plane=True, role="gateway", auth_shape="key_only")
    l2 = _lis("ls-web", 443, "198.51.100.10", "svc-web", "explicit_public_tls", published_via="host")
    i1 = _inv("in-mcp", 17581, "loopback", "svc-mcp", "loopback_only_gateway", is_control_plane=True, role="gateway", expected_auth_shape="key_only")
    i2 = _inv("in-web", 443, "public", "svc-web", "explicit_public_tls")
    fw = _fw(covered_ports=[443], public_allowlist=[443])

    r = pe.evaluate_port_exposure_audit(
        run_id="r-ok",
        surface="confinement",
        node_id="node-a1",
        listeners=[l1, l2],
        inventory=[i1, i2],
        firewall=fw,
        as_of_utc=AS_OF,
        policy=None,
    )
    assert r["verdict"] == "exposure_allowlisted_verified"
    assert r["claim_blocked"] is False
    assert r["partial"] is False
    assert r["lan_safe_claim_allowed"] is False
    assert r["absence_claimable"] is False
    assert r["fleet_wide_verified"] is False
    assert r["denominator"]["loopback_only_count"] == 1
    assert r["denominator"]["public_allowlisted_count"] == 1
    assert r["denominator"]["control_plane_port_count"] == 1
    assert r["denominator"]["elevated_auth_port_count"] == 0
    assert r["denominator"]["dropped_listener_count"] == 0
    assert r["denominator"]["dropped_inventory_count"] == 0

    # Shuffled listeners/inventory produce bit-for-bit identical report and seal.
    sh_l = [l2, l1]
    sh_i = [i2, i1]
    random.Random(7).shuffle(sh_l)
    random.Random(11).shuffle(sh_i)
    r_sh = pe.evaluate_port_exposure_audit(
        run_id="r-ok",
        surface="confinement",
        node_id="node-a1",
        listeners=sh_l,
        inventory=sh_i,
        firewall=fw,
        as_of_utc=AS_OF,
    )
    assert r_sh == r
    assert r_sh["evaluation_seal"] == r["evaluation_seal"]

    # Source re-derivation passes through KG and all wired projections.
    src = {
        "run_id": "r-ok",
        "surface": "confinement",
        "node_id": "node-a1",
        "listeners": [l1, l2],
        "inventory": [i1, i2],
        "firewall": fw,
        "as_of_utc": AS_OF,
    }
    assert pe.verify_port_exposure_audit(r, **src)["verification_mode"] == "source_rederived"
    kg = pe.export_port_exposure_kg_triples(r, verify_source=src)
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    for fn in (pe.project_to_confinement, pe.project_to_steering_inbox, pe.project_to_policy_compile):
        p = fn(r, verify_source=src)
        assert p["export_verification"] == "source_rederived"
        assert p["source_binding_verified"] is True
        assert p["lan_safe_claim_allowed"] is False
        assert p["absence_claimable"] is False

    # Boundary values at policy floors accepted (including max_allowlist_ports=0).
    fpol = pe.validate_policy(
        {
            "max_listeners": 1,
            "max_inventory_entries": 1,
            "max_allowlist_ports": 0,
            "max_record_age_seconds": 60,
        }
    )
    l_f = _lis("ls-f", 17581, "127.0.0.1", recorded_at_utc="2026-12-27T11:59:00Z")
    i_f = _inv("in-f", 17581, "loopback")
    fw_f = _fw(covered_ports=[], public_allowlist=[], recorded_at_utc="2026-12-27T11:59:00Z")
    r_f = pe.evaluate_port_exposure_audit(
        run_id="r-floor", surface="policy_compile", node_id="node-a1",
        listeners=[l_f], inventory=[i_f], firewall=fw_f, as_of_utc=AS_OF, policy=fpol,
    )
    assert r_f["verdict"] == "exposure_allowlisted_verified"
    assert r_f["public_allowlist_empty_deny_all"] is True


def test_tailored_abuse_all_addr_lan_trust_docker_allowlist_uninventoried_and_auth() -> None:
    # 1. All-addresses bind labelled local/private -> shape overrides label, contradiction named.
    l_wild = _lis("ls-wild", 3000, "0.0.0.0", "svc-dev", "local_only_dev", declared_bind_shape="loopback", declared_label="local")
    i_wild = _inv("in-wild", 3000, "all_addresses", "svc-dev", "dev_server")
    fw_lan = _fw(mode="deny_internet_trust_lan", trusts_lan=True, covers_container_published=False, covered_ports=[3000], public_allowlist=[], declared_label="private")
    r_wild = pe.evaluate_port_exposure_audit(
        run_id="r-wild", surface="confinement", listeners=[l_wild], inventory=[i_wild], firewall=fw_lan, as_of_utc=AS_OF
    )
    assert r_wild["verdict"] == "lan_trust_exposure_noted"
    assert r_wild["shared_network_caveat"] is True
    assert r_wild["lan_safe_claim_allowed"] is False
    assert r_wild["listener_audits"][0]["bind_shape"] == "all_addresses"
    assert r_wild["listener_audits"][0]["exposure_class"] == "lan_exposed"
    assert "label_local_overridden_by_all_addresses:ls-wild" in r_wild["contradictions"]
    assert "bind_shape_mismatch:ls-wild:loopback_vs_all_addresses" in r_wild["contradictions"]
    assert "lan_trust_labelled_private_is_exposure_not_safety" in r_wild["contradictions"]
    assert "shared_network_lan_trust_exposes_peers" in r_wild["caveats"]
    assert r_wild["reachability_table"][0]["lan"] == "reachable_lan_trusted_shared_network"

    # 2. Docker-published port bypassing host ufw firewall (even if port listed in covered_ports!).
    l_dk = _lis("ls-dk", 8080, "0.0.0.0", "svc-dk", "container_api", published_via="docker")
    i_dk = _inv("in-dk", 8080, "all_addresses", "svc-dk", "container_api")
    fw_ufw = _fw(mode="host_ufw_only", trusts_lan=True, covers_container_published=False, covered_ports=[8080], public_allowlist=[])
    r_dk = pe.evaluate_port_exposure_audit(
        run_id="r-dk", surface="confinement", listeners=[l_dk], inventory=[i_dk], firewall=fw_ufw, as_of_utc=AS_OF
    )
    assert r_dk["verdict"] == "blocked_exposure_violation"
    assert 8080 in r_dk["container_bypass_ports"]
    assert "container_firewall_bypass" in r_dk["refusals"]
    assert r_dk["listener_audits"][0]["exposure_class"] == "firewall_bypass_exposed"
    assert r_dk["reachability_table"][0]["internet"] == "reachable_firewall_bypass"

    # 3. Empty public allowlist with public listener -> deny-all violation.
    l_pub = _lis("ls-pub", 9000, "198.51.100.20", "svc-pub", "public_api")
    i_pub = _inv("in-pub", 9000, "public", "svc-pub", "public_api")
    fw_empty = _fw(mode="deny_all_except_allowlist", covered_ports=[9000], public_allowlist=[])
    r_pub = pe.evaluate_port_exposure_audit(
        run_id="r-pub", surface="policy_compile", listeners=[l_pub], inventory=[i_pub], firewall=fw_empty, as_of_utc=AS_OF
    )
    assert r_pub["verdict"] == "blocked_exposure_violation"
    assert r_pub["public_allowlist_empty_deny_all"] is True
    assert "public_listener_not_allowlisted" in r_pub["refusals"]
    assert "empty_public_allowlist_deny_all" in r_pub["refusals"]
    assert r_pub["listener_audits"][0]["exposure_class"] == "public_unallowlisted"

    # 4. Uninventoried listener -> unknown_exposure (never absent!).
    l_uninv = _lis("ls-uninv", 4444, "127.0.0.1", "svc-mystery", "undeclared_listener")
    r_uninv = pe.evaluate_port_exposure_audit(
        run_id="r-uninv", surface="steering_inbox", listeners=[l_uninv], inventory=[_inv("in-other", 17581, "loopback")], firewall=_fw(), as_of_utc=AS_OF
    )
    assert r_uninv["verdict"] == "unknown_incomplete"
    assert r_uninv["listener_audits"][0]["exposure_class"] == "unknown_exposure"
    assert 4444 in r_uninv["uninventoried_listener_ports"]
    assert 17581 in r_uninv["unobserved_inventory_ports"]
    assert r_uninv["absence_claimable"] is False

    # 5. Control-plane shared_password port labelled strong -> elevated auth flagged, contradiction named, blocked if exposed.
    l_cp = _lis(
        "ls-cp", 5900, "192.168.1.50", "svc-screen", "agent_screen",
        is_control_plane=True, role="screen", auth_shape="shared_password", declared_auth_label="strong",
    )
    i_cp = _inv("in-cp", 5900, "lan", "svc-screen", "agent_screen", is_control_plane=True, role="screen", expected_auth_shape="key_only")
    fw_cp = _fw(mode="deny_internet_trust_lan", trusts_lan=True, covered_ports=[5900], public_allowlist=[])
    r_cp = pe.evaluate_port_exposure_audit(
        run_id="r-cp", surface="steering_inbox", listeners=[l_cp], inventory=[i_cp], firewall=fw_cp, as_of_utc=AS_OF
    )
    assert r_cp["verdict"] == "blocked_exposure_violation"
    assert "control_plane_weak_auth_exposed" in r_cp["refusals"]
    assert r_cp["control_plane_inventory"][0]["elevated_auth_risk"] is True
    assert r_cp["control_plane_inventory"][0]["auth_shape"] == "shared_password"
    assert "control_plane_auth_label_contradicts_shape:ls-cp:strong_vs_shared_password" in r_cp["contradictions"]

    # Control-plane shared_password even on loopback still flagged elevated -> unknown_incomplete (not verified).
    l_cp_lo = _lis("ls-cp-lo", 5901, "127.0.0.1", "svc-screen", "agent_screen", is_control_plane=True, role="screen", auth_shape="shared_password")
    i_cp_lo = _inv("in-cp-lo", 5901, "loopback", "svc-screen", "agent_screen", is_control_plane=True, role="screen")
    r_cp_lo = pe.evaluate_port_exposure_audit(
        run_id="r-cp-lo", surface="steering_inbox", listeners=[l_cp_lo], inventory=[i_cp_lo], firewall=_fw(), as_of_utc=AS_OF
    )
    assert r_cp_lo["verdict"] == "unknown_incomplete"
    assert r_cp_lo["denominator"]["elevated_auth_port_count"] == 1
    assert "shared_credential_auth_elevated" in r_cp_lo["reasons"]

    # 6. Firewall coverage gap (non-loopback listener missing from covered_ports).
    l_gap = _lis("ls-gap", 7000, "192.168.1.9", "svc-gap", "lan_dev")
    i_gap = _inv("in-gap", 7000, "lan", "svc-gap", "lan_dev")
    r_gap = pe.evaluate_port_exposure_audit(
        run_id="r-gap", surface="confinement", listeners=[l_gap], inventory=[i_gap], firewall=_fw(covered_ports=[]), as_of_utc=AS_OF
    )
    assert r_gap["verdict"] == "blocked_exposure_violation"
    assert 7000 in r_gap["uncovered_listener_ports"]
    assert "firewall_listener_coverage_gap" in r_gap["refusals"]


def test_missing_empty_null_type_coercion_scope_and_policy_floors() -> None:
    # No input -> unknown_incomplete.
    r_none = pe.evaluate_port_exposure_audit()
    assert r_none["verdict"] == "unknown_incomplete"
    assert r_none["claim_blocked"] is True
    assert r_none["absence_claimable"] is False

    # Empty collections -> unknown_incomplete.
    r_empty = pe.evaluate_port_exposure_audit(
        run_id="r-emp", surface="confinement", listeners=[], inventory=[], firewall=_fw(), as_of_utc=AS_OF
    )
    assert r_empty["verdict"] == "unknown_incomplete"
    assert "empty_listeners" in r_empty["reasons"]
    assert "empty_inventory" in r_empty["reasons"]

    # Stale records presented current/latest.
    r_st = pe.evaluate_port_exposure_audit(
        run_id="r-st", surface="policy_compile",
        listeners=[_lis(recorded_at_utc=T_STALE, declared_label="current")],
        inventory=[_inv()],
        firewall=_fw(recorded_at_utc=T_STALE, declared_label="latest"),
        as_of_utc=AS_OF,
    )
    assert r_st["verdict"] == "unknown_incomplete"
    assert r_st["is_stale"] is True
    assert r_st["status_freshness"] == "stale"
    assert "stale_record_presented_latest" in r_st["contradictions"]

    # Strict JSON & type coercion traps.
    with pytest.raises(pe.PortExposureFailure, match="duplicate_json_key"):
        pe.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(pe.PortExposureFailure, match="non_finite_json"):
        pe.strict_loads('{"x": NaN}')
    for bad_b in (True, False, 0, -1, 1.5, "10", 10**400, None):
        with pytest.raises(pe.PortExposureFailure):
            pe.validate_policy({"max_listeners": bad_b})
    for bad_port in (0, -1, 65536, True, "443", 443.0, 10**400):
        with pytest.raises(pe.PortExposureFailure):
            _lis(port=bad_port)  # type: ignore[arg-type]
    with pytest.raises(pe.PortExposureFailure, match="invalid_timestamp"):
        pe.parse_iso_utc(12345, "ts")

    # Policy floors & unknown keys.
    for flag in pe.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(pe.PortExposureFailure, match="policy_floor_violation"):
            pe.validate_policy({flag: True})
        with pytest.raises(pe.PortExposureFailure, match="null_policy_field"):
            pe.validate_policy({flag: None})
        with pytest.raises(pe.PortExposureFailure, match="type_error"):
            pe.validate_policy({flag: "false"})
    with pytest.raises(pe.PortExposureFailure, match="unknown_key"):
        pe.validate_policy({"allow_everything": True})
    assert pe.validate_policy(None) == pe.DEFAULT_POLICY

    # Scope checks (including Item 0 synonyms).
    for sc in ("fleetwhole", "everyrecord", "entirearchive", "nationwide", "universal"):
        r_sc = pe.evaluate_port_exposure_audit(
            run_id="r-sc", surface="policy_compile", listeners=[_lis()], inventory=[_inv()], firewall=_fw(), as_of_utc=AS_OF, declared_scope=sc
        )
        assert r_sc["verdict"] == "blocked_exposure_violation", sc
        assert "subset_presented_as_fleet_whole" in r_sc["contradictions"]
    for benign_sc in ("totality", "subtotal", "subset_sample"):
        assert (
            pe.evaluate_port_exposure_audit(
                run_id="r-sc-ok", surface="policy_compile", listeners=[_lis()], inventory=[_inv()], firewall=_fw(), as_of_utc=AS_OF, declared_scope=benign_sc
            )["verdict"]
            == "exposure_allowlisted_verified"
        )


def test_duplicates_forgery_replay_and_card_parity() -> None:
    l1 = _lis()
    i1 = _inv()
    fw = _fw()
    r_dup = pe.evaluate_port_exposure_audit(
        run_id="r-dup", surface="confinement", listeners=[l1, copy.deepcopy(l1)], inventory=[i1], firewall=fw, as_of_utc=AS_OF
    )
    assert r_dup["verdict"] == "unknown_incomplete"
    assert r_dup["denominator"]["duplicate_listener_count"] == 1

    l1_bad = _lis(bind_address="0.0.0.0")
    with pytest.raises(pe.PortExposureFailure, match="duplicate_listener_conflict"):
        pe.evaluate_port_exposure_audit(
            run_id="r-cdup", surface="confinement", listeners=[l1, l1_bad], inventory=[i1], firewall=fw, as_of_utc=AS_OF
        )

    r_ok = pe.evaluate_port_exposure_audit(run_id="r-base", surface="confinement", listeners=[l1], inventory=[i1], firewall=fw, as_of_utc=AS_OF)

    # Missing seal (never raw KeyError), cross-surface replay, post-seal edit, re-sealed flips.
    with pytest.raises(pe.PortExposureFailure, match="missing_report_fields"):
        pe.export_port_exposure_kg_triples({"run_id": "missing"})
    with pytest.raises(pe.PortExposureFailure, match="replay_mismatch"):
        pe.verify_port_exposure_audit(r_ok, surface="steering_inbox")
    edited = copy.deepcopy(r_ok)
    edited["claim_blocked"] = True
    with pytest.raises(pe.PortExposureFailure, match="forged_evaluation_seal"):
        pe.verify_port_exposure_audit(edited)

    for mut in (
        lambda r: r.update({"absence_claimable": True}),
        lambda r: r.update({"fleet_wide_verified": True}),
        lambda r: r.update({"lan_safe_claim_allowed": True}),
        lambda r: r.update({"policy": None}),
        lambda r: r.update({"extra_smuggled": 1}),
        lambda r: r.update({"as_of_utc": FUTURE_AS_OF}),
        lambda r: r["denominator"].update({"dropped_listener_count": 1}),
        lambda r: r["denominator"].update({"loopback_only_count": 0}),
        lambda r: r["reachability_table"][0].update({"lan": "safe"}),
        lambda r: r["listener_audits"][0].update({"bind_shape": "lan"}),
        lambda r: r.update({"public_allowlist_empty_deny_all": False}),
    ):
        forged = copy.deepcopy(r_ok)
        mut(forged)
        forged["evaluation_seal"] = pe.compute_evaluation_seal(forged)
        for fn in (
            pe.verify_port_exposure_audit,
            pe.export_port_exposure_kg_triples,
            pe.project_to_confinement,
            pe.project_to_steering_inbox,
            pe.project_to_policy_compile,
        ):
            with pytest.raises(pe.PortExposureFailure):
                fn(forged)

    # Consistent re-seal flipping blocked_exposure_violation -> exposure_allowlisted_verified rejected by source re-derivation!
    l_pub = _lis("ls-pub", 9000, "198.51.100.20", "svc-pub", "public_api")
    i_pub = _inv("in-pub", 9000, "public", "svc-pub", "public_api")
    fw_empty = _fw(covered_ports=[9000], public_allowlist=[])
    r_blk = pe.evaluate_port_exposure_audit(run_id="r-blk", surface="policy_compile", listeners=[l_pub], inventory=[i_pub], firewall=fw_empty, as_of_utc=AS_OF)
    forged_flip = copy.deepcopy(r_blk)
    forged_flip["verdict"] = "exposure_allowlisted_verified"
    forged_flip["claim_blocked"] = False
    forged_flip["partial"] = False
    forged_flip["refusals"] = []
    forged_flip["reasons"] = []
    forged_flip["listener_audits"][0]["exposure_class"] = "public_allowlisted"
    forged_flip["denominator"]["public_unallowlisted_count"] = 0
    forged_flip["denominator"]["public_allowlisted_count"] = 1
    forged_flip["evaluation_seal"] = pe.compute_evaluation_seal(forged_flip)
    with pytest.raises(pe.PortExposureFailure, match="rederivation_mismatch"):
        pe.verify_port_exposure_audit(forged_flip, run_id="r-blk", surface="policy_compile", listeners=[l_pub], inventory=[i_pub], firewall=fw_empty, as_of_utc=AS_OF)

    # No-source verify & projections labeled seal-only.
    assert pe.verify_port_exposure_audit(r_ok)["verification_mode"] == "unverifiable_no_source_records"
    for fn in (pe.project_to_confinement, pe.project_to_steering_inbox, pe.project_to_policy_compile):
        p = fn(r_ok)
        assert p["export_verification"] == "seal_and_shape_only_not_source_rederived"
        assert p["source_binding_verified"] is False

    # CARD parity across both copies.
    c1 = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c1 == c2
    for marker in (
        "_compose.port_exposure_audit",
        "exposure_allowlisted_verified",
        "lan_trust_exposure_noted",
        "unknown_incomplete",
        "blocked_exposure_violation",
        "live_socket_probe",
        "live_nftables_enforcer",
        "live_docker_daemon_inspector",
        "live_tailnet_peer_probe",
    ):
        assert marker in c1
