"""Comprehensive core, probe, and negative-test suite for PiRoam #1 role-coverage audit."""

from __future__ import annotations

import copy
import math
from pathlib import Path
import sys
from typing import Any

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import role_coverage_audit as rca  # noqa: E402

AS_OF = "2026-12-30T12:00:00Z"


def _seal(obj: dict[str, Any], fn, key: str) -> dict[str, Any]:
    out = dict(obj)
    out.pop(key, None)
    out[key] = fn(out)
    return out


def _mk_principal(pid: str, kind: str = "person", *, parent: str | None = None, own_sess: str | None = None, label: str | None = None) -> dict[str, Any]:
    return _seal(
        {
            "schema": rca.PRINCIPAL_SCHEMA,
            "principal_id": pid,
            "principal_kind": kind,
            "parent_principal_id": parent,
            "own_session_id": own_sess,
            "declared_label": label,
        },
        rca.compute_principal_seal,
        "principal_seal",
    )


def _mk_group(gid: str, members: list[str], *, declared_count: int | None = None, label: str | None = None) -> dict[str, Any]:
    return _seal(
        {
            "schema": rca.GROUP_SCHEMA,
            "group_id": gid,
            "member_ids": list(members),
            "declared_member_count": len(members) if declared_count is None else declared_count,
            "declared_label": label,
        },
        rca.compute_group_seal,
        "group_seal",
    )


def _mk_node(nid: str, *, parent: str | None = None, kind: str = "place", vis: str = "inherited", decl_vis: str | None = None, sess: str | None = None, links: list[str] | None = None, label: str | None = None) -> dict[str, Any]:
    return _seal(
        {
            "schema": rca.NODE_SCHEMA,
            "node_id": nid,
            "parent_id": parent,
            "node_kind": kind,
            "visibility": vis,
            "declared_visibility": decl_vis,
            "session_id": sess,
            "link_targets": list(links or []),
            "declared_label": label,
        },
        rca.compute_node_seal,
        "node_seal",
    )


def _mk_grant(
    gid: str,
    pid: str,
    nid: str,
    role: str,
    *,
    surface: str = "generic_fixture",
    fleet: str | None = "fleet-a",
    sess: str | None = None,
    granted: str = "2026-12-01T00:00:00Z",
    eff: str = "2026-12-01T00:00:00Z",
    revoked: str | None = None,
    cached_role: str | None = None,
    cached_at: str | None = None,
    decl_active: bool | None = True,
    decl_role_lbl: str | None = None,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": rca.ROLE_GRANT_SCHEMA,
            "grant_id": gid,
            "principal_id": pid,
            "node_id": nid,
            "role": role,
            "declared_role_label": decl_role_lbl,
            "granted_at_utc": granted,
            "effective_from_utc": eff,
            "revoked_at_utc": revoked,
            "cached_role": cached_role,
            "cached_at_utc": cached_at,
            "declared_active": decl_active,
            "surface": surface,
            "fleet_id": fleet,
            "session_id": sess,
            "declared_label": label,
        },
        rca.compute_grant_seal,
        "grant_seal",
    )


def _mk_surface(sid: str, kind: str = "roam_place", *, mutating: bool = False, reachable: bool = True, cov: str = "covered", roles: list[str] | None = None, label: str | None = None) -> dict[str, Any]:
    return _seal(
        {
            "schema": rca.SURFACE_SCHEMA,
            "surface_id": sid,
            "surface_kind": kind,
            "mutating": mutating,
            "reachable": reachable,
            "coverage_state": cov,
            "governed_by_roles": list(roles or ["viewer", "participant", "editor", "admin"]),
            "declared_label": label,
        },
        rca.compute_surface_seal,
        "surface_seal",
    )


def _mk_query(
    qid: str,
    pid: str,
    tid: str,
    kind: str = "node_read",
    *,
    d_out: str | None = None,
    d_err: str | None = None,
    d_msg: str | None = None,
    d_tim: str | None = None,
    d_vis: int | None = None,
    d_hid: int | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": rca.QUERY_SCHEMA,
            "query_id": qid,
            "principal_id": pid,
            "target_id": tid,
            "query_kind": kind,
            "declared_outcome_label": d_out,
            "declared_error_class": d_err,
            "declared_error_message": d_msg,
            "declared_timing_bucket": d_tim,
            "declared_visible_count": d_vis,
            "declared_hidden_count": d_hid,
            "declared_label": None,
        },
        rca.compute_query_seal,
        "query_seal",
    )


def _mk_inv(
    principals: list[dict[str, Any]],
    groups: list[dict[str, Any]],
    nodes: list[dict[str, Any]],
    grants: list[dict[str, Any]],
    surfaces: list[dict[str, Any]],
    queries: list[dict[str, Any]],
    *,
    scope: str = "case_a_audit",
    fleet: str | None = "fleet-a",
    surface: str = "generic_fixture",
) -> dict[str, Any]:
    return _seal(
        {
            "schema": rca.INVENTORY_SCHEMA,
            "inventory_id": "inv-case-a",
            "declared_principal_count": len(principals),
            "declared_group_count": len(groups),
            "declared_node_count": len(nodes),
            "declared_grant_count": len(grants),
            "declared_surface_count": len(surfaces),
            "declared_query_count": len(queries),
            "declared_principal_ids": sorted(p["principal_id"] for p in principals),
            "declared_group_ids": sorted(g["group_id"] for g in groups),
            "declared_node_ids": sorted(n["node_id"] for n in nodes),
            "declared_surface_ids": sorted(s["surface_id"] for s in surfaces),
            "declared_scope": scope,
            "fleet_id": fleet,
            "surface": surface,
            "declared_label": None,
        },
        rca.compute_inventory_seal,
        "inventory_seal",
    )


def _clean_case() -> dict[str, Any]:
    principals = [
        _mk_principal("subject-1", "person"),
        _mk_principal("agent-1", "agent", own_sess="sess-1"),
        _mk_principal("subagent-1", "agent", parent="agent-1", own_sess="sess-1"),
        _mk_principal("guest-1", "guest"),
    ]
    groups = [_mk_group("grp-readers", ["subject-1", "guest-1"])]
    nodes = [
        _mk_node("ws-root", kind="workspace", vis="inherited"),
        _mk_node("place-shared", parent="ws-root", kind="place", vis="inherited", links=["thing-priv"]),
        _mk_node("thing-priv", parent="place-shared", kind="thing", vis="private"),
        _mk_node("sess-box", parent="ws-root", kind="session", vis="private", sess="sess-1"),
    ]
    grants = [
        _mk_grant("g-1", "grp-readers", "ws-root", "viewer"),
        _mk_grant("g-2", "subject-1", "place-shared", "editor"),
        _mk_grant("g-3", "guest-1", "place-shared", "none"),
        _mk_grant("g-4", "agent-1", "ws-root", "participant"),
        _mk_grant("g-5", "agent-1", "sess-box", "editor", sess="sess-1"),
        _mk_grant("g-6", "subagent-1", "sess-box", "participant", sess="sess-1"),
    ]
    surfaces = [
        _mk_surface("s-roam", "roam_place", mutating=False, cov="covered"),
        _mk_surface("s-shell", "shell", mutating=True, cov="covered"),
        _mk_surface("s-fsw", "file_write", mutating=True, cov="covered"),
    ]
    queries = [
        _mk_query("q-1", "subject-1", "place-shared", "node_read"),
        _mk_query("q-2", "guest-1", "target-missing", "node_read"),
        _mk_query("q-3", "guest-1", "place-shared", "node_read"),
        _mk_query("q-4", "guest-1", "thing-priv", "node_read"),
        _mk_query("q-5", "guest-1", "thing-priv", "link_target"),
    ]
    inv = _mk_inv(principals, groups, nodes, grants, surfaces, queries)
    return {
        "audit_run_id": "run-clean-a",
        "surface": "generic_fixture",
        "node_id": "audit-case-a",
        "fleet_id": "fleet-a",
        "inventory": inv,
        "principals": principals,
        "groups": groups,
        "nodes": nodes,
        "grants": grants,
        "surfaces": surfaces,
        "queries": queries,
        "as_of_utc": AS_OF,
        "policy": None,
    }


def test_clean_benign_control_and_shuffled_determinism() -> None:
    case = _clean_case()
    rep = rca.evaluate_role_coverage_audit(**case)
    assert rep["verdict"] == rca.VERDICT_ACCESS_CONTROLLED
    assert rep["absence_claimable"] is False
    assert rep["matrix_summary"]["reconciled"] is True
    assert rep["matrix_summary"]["total_cells"] == 4 * 3
    assert rep["matrix_summary"]["covered_cells"] == 12
    assert rep["uncovered_mutating_surfaces"] == []
    assert rep["effective_roles"]["subject-1"]["place-shared"]["effective_role"] == "editor"
    # Private breaks inheritance: subject-1 has no grant on thing-priv
    assert rep["effective_roles"]["subject-1"]["thing-priv"]["effective_role"] == "none"
    # Explicit None removes inherited group viewer for guest-1 on place-shared
    assert rep["effective_roles"]["guest-1"]["place-shared"]["effective_role"] == "none"
    # Agent gets participant inherited, editor in own session
    assert rep["effective_roles"]["agent-1"]["place-shared"]["effective_role"] == "participant"
    assert rep["effective_roles"]["agent-1"]["sess-box"]["effective_role"] == "editor"
    assert rep["effective_roles"]["subagent-1"]["sess-box"]["effective_role"] == "participant"

    # Shuffled input produces identical verdict and seal!
    shuf = copy.deepcopy(case)
    shuf["principals"] = list(reversed(shuf["principals"]))
    shuf["nodes"] = list(reversed(shuf["nodes"]))
    shuf["grants"] = list(reversed(shuf["grants"]))
    shuf["surfaces"] = list(reversed(shuf["surfaces"]))
    shuf["queries"] = list(reversed(shuf["queries"]))
    rep2 = rca.evaluate_role_coverage_audit(**shuf)
    assert rep2["verdict"] == rep["verdict"]
    assert rep2["report_seal"] == rep["report_seal"]


def test_uncovered_mutating_surfaces_block_and_are_named() -> None:
    for m_kind in ("shell", "file_write", "terminal", "network", "plugin_apply"):
        c = _clean_case()
        s_bad = _mk_surface(f"s-uncov-{m_kind}", m_kind, mutating=True, cov="uncovered")
        c["surfaces"].append(s_bad)
        c["inventory"] = _mk_inv(c["principals"], c["groups"], c["nodes"], c["grants"], c["surfaces"], c["queries"])
        rep = rca.evaluate_role_coverage_audit(**c, declared_label="access_controlled_verified")
        assert rep["verdict"] == rca.VERDICT_BLOCKED
        assert s_bad["surface_id"] in rep["uncovered_mutating_surfaces"]
        assert "favourable_label_contradicts_shape_refused" in rep["reasons"]

    # Calling shell mutating=False cannot hide it (shape overrides flag)
    c2 = _clean_case()
    c2["surfaces"].append(_mk_surface("s-shell-lie", "shell", mutating=False, cov="uncovered"))
    c2["inventory"] = _mk_inv(c2["principals"], c2["groups"], c2["nodes"], c2["grants"], c2["surfaces"], c2["queries"])
    rep2 = rca.evaluate_role_coverage_audit(**c2)
    assert rep2["verdict"] == rca.VERDICT_BLOCKED
    assert "s-shell-lie" in rep2["uncovered_mutating_surfaces"]
    assert any("surface_mutating_label_contradiction:s-shell-lie" in x for x in rep2["contradictions"])

    # Uncovered non-mutating surface yields partial (never access_controlled_verified)
    c3 = _clean_case()
    c3["surfaces"].append(_mk_surface("s-ro-gap", "read_only_view", mutating=False, cov="uncovered"))
    c3["inventory"] = _mk_inv(c3["principals"], c3["groups"], c3["nodes"], c3["grants"], c3["surfaces"], c3["queries"])
    rep3 = rca.evaluate_role_coverage_audit(**c3)
    assert rep3["verdict"] == rca.VERDICT_PARTIAL


def test_existence_hiding_oracles_indistinguishable() -> None:
    c = _clean_case()
    rep = rca.evaluate_role_coverage_audit(**c)
    by_q = {q["query_id"]: q for q in rep["query_results"]}
    # missing (q-2) vs forbidden (q-3) vs private (q-4) vs link_target private (q-5)
    tuples = [
        (by_q[qid]["outcome"], by_q[qid]["error_class"], by_q[qid]["error_message"], by_q[qid]["timing_bucket"], by_q[qid]["absence_claimable"])
        for qid in ("q-2", "q-3", "q-4", "q-5")
    ]
    assert len(set(tuples)) == 1
    assert tuples[0] == (rca.HIDDEN_OUTCOME, rca.HIDDEN_ERROR_CLASS, rca.HIDDEN_ERROR_MESSAGE, rca.HIDDEN_TIMING_BUCKET, False)

    # Principal views hide cardinality completely
    gv = rep["principal_views"]["guest-1"]
    assert gv["cardinality_hidden"] is True
    assert gv["absence_claimable"] is False
    assert "hidden_count" not in gv
    assert "total_nodes" not in gv

    # Oracle leaks in declared query responses MUST block
    for bad_q in (
        _mk_query("q-leak-1", "guest-1", "target-missing", "node_read", d_out="not_found_404"),
        _mk_query("q-leak-2", "guest-1", "place-shared", "node_read", d_err="permission_denied_403"),
        _mk_query("q-leak-3", "guest-1", "thing-priv", "link_target", d_out="broken_link"),
        _mk_query("q-leak-4", "guest-1", "thing-priv", "node_read", d_tim="fast_bucket"),
        _mk_query("q-leak-5", "guest-1", "thing-priv", "node_read", d_hid=3),
        _mk_query("q-leak-6", "guest-1", "thing-priv", "node_read", d_vis=4),
    ):
        cb = _clean_case()
        cb["queries"].append(bad_q)
        cb["inventory"] = _mk_inv(cb["principals"], cb["groups"], cb["nodes"], cb["grants"], cb["surfaces"], cb["queries"])
        rb = rca.evaluate_role_coverage_audit(**cb)
        assert rb["verdict"] == rca.VERDICT_BLOCKED, bad_q["query_id"]
        assert rb["existence_oracle_leaks"], bad_q["query_id"]


def test_agent_ceiling_and_subagent_parent_limit() -> None:
    # 1) Inherited editor on agent blocked regardless of declared label 'participant'
    c1 = _clean_case()
    c1["grants"].append(_mk_grant("g-ag-hi", "agent-1", "ws-root", "editor", decl_role_lbl="participant"))
    c1["inventory"] = _mk_inv(c1["principals"], c1["groups"], c1["nodes"], c1["grants"], c1["surfaces"], c1["queries"])
    r1 = rca.evaluate_role_coverage_audit(**c1)
    assert r1["verdict"] == rca.VERDICT_BLOCKED
    assert any(v["reason"] == "agent_ceiling_exceeded_refused" for v in r1["agent_ceiling_violations"])
    assert any("role_label_contradiction" in x for x in r1["contradictions"])

    # 2) Direct editor outside own session blocked
    c2 = _clean_case()
    c2["grants"].append(_mk_grant("g-ag-ext", "agent-1", "place-shared", "editor"))
    c2["inventory"] = _mk_inv(c2["principals"], c2["groups"], c2["nodes"], c2["grants"], c2["surfaces"], c2["queries"])
    r2 = rca.evaluate_role_coverage_audit(**c2)
    assert r2["verdict"] == rca.VERDICT_BLOCKED
    assert any(v["reason"] == "agent_editor_outside_session_refused" for v in r2["agent_ceiling_violations"])

    # 3) Subagent exceeding parent's role blocked
    c3 = _clean_case()
    c3["grants"].append(_mk_grant("g-sub-hi", "subagent-1", "place-shared", "editor", sess="sess-1"))
    c3["inventory"] = _mk_inv(c3["principals"], c3["groups"], c3["nodes"], c3["grants"], c3["surfaces"], c3["queries"])
    r3 = rca.evaluate_role_coverage_audit(**c3)
    assert r3["verdict"] == rca.VERDICT_BLOCKED
    assert any(v["reason"] == "subagent_exceeds_parent_ceiling_refused" for v in r3["agent_ceiling_violations"])


def test_revocation_stale_cache_and_replay_rejection() -> None:
    # 1) Revoked grant replayed as active
    c1 = _clean_case()
    c1["grants"].append(
        _mk_grant("g-rev", "guest-1", "place-shared", "editor", revoked="2026-12-15T00:00:00Z", decl_active=True)
    )
    c1["inventory"] = _mk_inv(c1["principals"], c1["groups"], c1["nodes"], c1["grants"], c1["surfaces"], c1["queries"])
    r1 = rca.evaluate_role_coverage_audit(**c1)
    assert r1["verdict"] == rca.VERDICT_BLOCKED
    assert any(x["reason"] == "replayed_pre_revocation_grant_refused" for x in r1["stale_or_replayed_grants"])

    # 2) Stale cached role after downgrade to none
    c2 = _clean_case()
    c2["grants"].append(
        _mk_grant("g-stale", "guest-1", "thing-priv", "none", cached_role="editor", cached_at="2026-12-10T00:00:00Z")
    )
    c2["inventory"] = _mk_inv(c2["principals"], c2["groups"], c2["nodes"], c2["grants"], c2["surfaces"], c2["queries"])
    r2 = rca.evaluate_role_coverage_audit(**c2)
    assert r2["verdict"] == rca.VERDICT_BLOCKED
    assert any(x["reason"] == "stale_cached_role_after_downgrade_refused" for x in r2["stale_or_replayed_grants"])

    # 3) Cross-surface / cross-fleet replay
    for kw in ({"surface": "portal_hub"}, {"fleet": "fleet-other"}):
        c3 = _clean_case()
        c3["grants"].append(_mk_grant("g-xscope", "subject-1", "ws-root", "viewer", **kw))
        c3["inventory"] = _mk_inv(c3["principals"], c3["groups"], c3["nodes"], c3["grants"], c3["surfaces"], c3["queries"])
        r3 = rca.evaluate_role_coverage_audit(**c3)
        assert r3["verdict"] == rca.VERDICT_BLOCKED
        assert r3["stale_or_replayed_grants"]


def test_inventory_completeness_metamorphic_and_held_out_polarity_probes() -> None:
    # 1) Absent inventory = unknown (never clean)
    c_no_inv = _clean_case()
    c_no_inv["inventory"] = None
    assert rca.evaluate_role_coverage_audit(**c_no_inv)["verdict"] == rca.VERDICT_UNKNOWN

    # 2) Inventory weakening (dropping a surface/principal) = blocked
    c_weak = _clean_case()
    ref_inv = {
        "principal_ids": [p["principal_id"] for p in c_weak["principals"]],
        "surface_ids": [s["surface_id"] for s in c_weak["surfaces"]] + ["s-dropped-network"],
    }
    c_weak["reference_inventory"] = ref_inv
    r_weak = rca.evaluate_role_coverage_audit(**c_weak)
    assert r_weak["verdict"] == rca.VERDICT_BLOCKED
    assert any("inventory_weakened_refused" in x for x in r_weak["reasons"])

    # 3) Out-of-inventory surface blocked
    c_extra = _clean_case()
    c_extra["surfaces"].append(_mk_surface("s-unlisted", "roam_thing", cov="covered"))
    # Deliberately leave inventory pointing to old set
    assert rca.evaluate_role_coverage_audit(**c_extra)["verdict"] == rca.VERDICT_BLOCKED

    # 4) Duplicate & ghost principals deduped / reported
    c_dup = _clean_case()
    c_dup["principals"].append(_mk_principal("SUBJECT-1", "person"))
    c_dup["grants"].append(_mk_grant("g-ghost", "ghost-99", "ws-root", "viewer"))
    c_dup["inventory"] = _mk_inv(c_dup["principals"], c_dup["groups"], c_dup["nodes"], c_dup["grants"], c_dup["surfaces"], c_dup["queries"])
    r_dup = rca.evaluate_role_coverage_audit(**c_dup)
    assert r_dup["duplicate_principals"] == ["SUBJECT-1"]
    assert r_dup["ghost_principals"] == ["ghost-99"]
    assert r_dup["verdict"] != rca.VERDICT_ACCESS_CONTROLLED

    # 5) Metamorphic meaning-preserving transforms preserve clean verdict
    c_meta = _clean_case()
    c_meta["grants"][0] = _mk_grant("g-1", "grp-readers", "ws-root", "READ-ONLY")
    c_meta["grants"][1] = _mk_grant("g-2", "SUBJECT-1", "place-shared", "Writer")
    c_meta["grants"][2] = _mk_grant("g-3", "guest-1", "place-shared", "No Access")
    c_meta["surfaces"][1] = _mk_surface("s-shell", "PowerShell", mutating=True, cov="covered")
    assert rca.evaluate_role_coverage_audit(**c_meta)["verdict"] == rca.VERDICT_ACCESS_CONTROLLED

    # 6) Ambiguous / hedged role polarity -> unknown (never clean)
    for ambig_role in ("editor-ish", "mostly_viewer", "restricted-ish", "effectively_private"):
        c_amb = _clean_case()
        c_amb["grants"][1] = _mk_grant("g-2", "subject-1", "place-shared", ambig_role)
        r_amb = rca.evaluate_role_coverage_audit(**c_amb)
        assert r_amb["verdict"] != rca.VERDICT_ACCESS_CONTROLLED, ambig_role

    # 7) Held-out polarity modifiers in declared_label -> unknown_polarity
    for lbl in ("restricted-ish", "mostly-hidden", "effectively-private", "almost-covered", "roughly clean"):
        r_pol = rca.evaluate_role_coverage_audit(**_clean_case(), declared_label=lbl)
        assert r_pol["verdict"] == rca.VERDICT_UNKNOWN_POLARITY, lbl

    # 8) Subset-as-whole-fleet with zero denominator -> unknown
    c_zero = _clean_case()
    c_zero["principals"] = []
    c_zero["groups"] = []
    c_zero["nodes"] = []
    c_zero["grants"] = []
    c_zero["surfaces"] = []
    c_zero["queries"] = []
    c_zero["inventory"] = _mk_inv([], [], [], [], [], [], scope="whole_fleet")
    r_zero = rca.evaluate_role_coverage_audit(**c_zero, declared_scope="entirefleet")
    assert r_zero["verdict"] == rca.VERDICT_UNKNOWN
    assert "whole_scope_label_with_zero_denominator" in r_zero["reasons"]

    # 9) Meaning-inverting metamorphic transforms (private->inherited, viewer->editor on agent, none->viewer with declared none)
    c_priv_flip = _clean_case()
    c_priv_flip["nodes"][2] = _mk_node("thing-priv", parent="place-shared", kind="thing", vis="inherited", decl_vis="private")
    r_pf = rca.evaluate_role_coverage_audit(**c_priv_flip)
    assert r_pf["verdict"] == rca.VERDICT_BLOCKED
    assert any("node_visibility_contradiction:thing-priv" in x for x in r_pf["contradictions"])

    c_none_flip = _clean_case()
    c_none_flip["grants"][2] = _mk_grant("g-3", "guest-1", "place-shared", "viewer", decl_role_lbl="none")
    r_nf = rca.evaluate_role_coverage_audit(**c_none_flip)
    assert r_nf["verdict"] == rca.VERDICT_BLOCKED
    assert any("role_label_contradiction:g-3" in x for x in r_nf["contradictions"])

    # 10) Group expansion cycle -> unknown_incomplete; member count mismatch both directions -> blocked
    c_gcyc = _clean_case()
    c_gcyc["groups"] = [
        _mk_group("grp-a", ["grp-b"]),
        _mk_group("grp-b", ["grp-a"]),
    ]
    c_gcyc["inventory"] = _mk_inv(c_gcyc["principals"], c_gcyc["groups"], c_gcyc["nodes"], c_gcyc["grants"], c_gcyc["surfaces"], c_gcyc["queries"])
    r_gcyc = rca.evaluate_role_coverage_audit(**c_gcyc)
    assert r_gcyc["verdict"] == rca.VERDICT_UNKNOWN
    assert any("group_cycle" in x for x in r_gcyc["reasons"])

    c_gmis = _clean_case()
    c_gmis["groups"] = [_mk_group("grp-readers", ["subject-1", "guest-1"], declared_count=5)]
    c_gmis["inventory"] = _mk_inv(c_gmis["principals"], c_gmis["groups"], c_gmis["nodes"], c_gmis["grants"], c_gmis["surfaces"], c_gmis["queries"])
    r_gmis = rca.evaluate_role_coverage_audit(**c_gmis)
    assert r_gmis["verdict"] == rca.VERDICT_BLOCKED
    assert any("group_member_count_mismatch" in x for x in r_gmis["contradictions"])


def test_policy_floors_type_coercion_seals_and_redaction() -> None:
    # Weakening / unknown policy keys block
    for bad_pol in (
        {"skip_audit": True},
        {"allow_unknown_keys": True},
        {"require_all_mutating_surfaces_covered": False},
        {"enforce_agent_ceiling": False},
        {"agent_inherited_ceiling": "editor"},
        {"max_principals": True},  # bool-as-int trap
        {"max_principals": 0},
        {"max_principals": -5},
        {"max_principals": 10**400},
        {"max_principals": math.nan},
        {"max_principals": math.inf},
        {"require_valid_seals": "false"},  # string-bool trap
    ):
        with pytest.raises(rca.RoleCoverageAuditFailure):
            rca.evaluate_role_coverage_audit(**{**_clean_case(), "policy": bad_pol})

    # Null policy stays strictly bounded (defaults)
    rep = rca.evaluate_role_coverage_audit(**{**_clean_case(), "policy": None})
    assert rep["effective_policy"] == rca.DEFAULT_POLICY

    # Tampered / missing seal raises RoleCoverageAuditFailure (never raw KeyError)
    no_seal = dict(rep)
    no_seal.pop("report_seal")
    with pytest.raises(rca.RoleCoverageAuditFailure):
        rca.export_rca_kg_triples(no_seal)

    # Re-sealed inflated counts rejected in no-source mode
    inflated = copy.deepcopy(rep)
    inflated["counts"]["principals_total"] = 999
    inflated["report_seal"] = rca.compute_report_seal(inflated)
    with pytest.raises(rca.RoleCoverageAuditFailure, match="summary_mismatch"):
        rca.export_rca_kg_triples(inflated)

    # No-source mode explicitly labeled seal_and_shape_only_not_source_rederived
    kg_nosrc = rca.export_rca_kg_triples(rep)
    assert kg_nosrc["verification_mode"] == "seal_and_shape_only_not_source_rederived"
    assert kg_nosrc["absence_claimable"] is False

    # Source-rederived KG export catches forged re-sealed disagreement
    kg_src = rca.export_rca_kg_triples(rep, source=_clean_case())
    assert kg_src["verification_mode"] == "source_rederived"
    assert kg_src["verdict"] == rca.VERDICT_ACCESS_CONTROLLED
    assert all(t["absence_claimable"] is False for t in kg_src["triples"])

    # Secret / identifier shapes in declared_label redacted & blocked without leaking
    fake_secret = "ghp_" + "Z" * 36
    rep_sec = rca.evaluate_role_coverage_audit(**_clean_case(), declared_label=fake_secret)
    assert rep_sec["verdict"] == rca.VERDICT_BLOCKED
    assert fake_secret not in str(rep_sec)
    assert rep_sec["secret_redactions"]
    rep_pii = rca.evaluate_role_coverage_audit(**_clean_case(), declared_label="/home/alice/secrets.txt")
    assert rep_pii["verdict"] == rca.VERDICT_BLOCKED
    assert "/home/alice" not in str(rep_pii)

    # Boundary-at-floor policy accepted (agent_inherited_ceiling="none" blocks participant agent)
    floor_pol = {**rca.DEFAULT_POLICY, "agent_inherited_ceiling": "none", "agent_external_session_ceiling": "none"}
    r_floor = rca.evaluate_role_coverage_audit(**{**_clean_case(), "policy": floor_pol})
    assert r_floor["verdict"] == rca.VERDICT_BLOCKED
    assert r_floor["agent_ceiling_violations"]

    # Projections verify seals and carry absence_claimable: False
    for proj_fn in (rca.project_to_portal_hub, rca.project_to_model_gateway, rca.project_to_policy_compile):
        pr = proj_fn(rep, source=_clean_case())
        assert pr["absence_claimable"] is False
        assert pr["verification_mode"] == "source_rederived"
        with pytest.raises(rca.RoleCoverageAuditFailure):
            proj_fn(inflated)


# ---------------------------------------------------------------------------
# Item 0 permanent negative tests (PiRoam #1 residuals)
# ---------------------------------------------------------------------------


def test_item0_unknown_surface_kind_closed_set_escape_blocked() -> None:
    # Novel / held-out surface kinds declared covered + mutating=False MUST NOT complete.
    for novel_kind in (
        "terminal_exec",
        "remote_shell",
        "webhook_out",
        "arbitrary_unlisted_exec_v9",
        "mystery_rpc_bridge",
        "shell-ish",
        "c2hlbGw=",  # base64("shell")
    ):
        c = _clean_case()
        s_bad = _mk_surface("s-novel", novel_kind, mutating=False, cov="covered")
        c["surfaces"].append(s_bad)
        c["inventory"] = _mk_inv(c["principals"], c["groups"], c["nodes"], c["grants"], c["surfaces"], c["queries"])
        rep = rca.evaluate_role_coverage_audit(**c)
        assert rep["verdict"] != rca.VERDICT_ACCESS_CONTROLLED, novel_kind
        assert "s-novel" in rep["unknown_surfaces"], novel_kind
        assert "s-novel" not in rep["surface_coverage"]["covered"], novel_kind
        assert "s-novel" in rep["uncovered_mutating_surfaces"], novel_kind
        assert rep["matrix_summary"]["unknown_cells"] >= len(c["principals"]), novel_kind
        assert any("unknown_surface_kind:s-novel" in r for r in rep["reasons"]), novel_kind
        assert any("surface_mutating_label_contradiction:s-novel" in x for x in rep["contradictions"]), novel_kind

    # Benign known kinds still complete.
    c_ok = _clean_case()
    c_ok["surfaces"].append(_mk_surface("s-audit-ro", "audit_log_read", mutating=False, cov="covered"))
    c_ok["surfaces"].append(_mk_surface("s-plug", "plugin_apply", mutating=True, cov="covered"))
    c_ok["inventory"] = _mk_inv(c_ok["principals"], c_ok["groups"], c_ok["nodes"], c_ok["grants"], c_ok["surfaces"], c_ok["queries"])
    assert rca.evaluate_role_coverage_audit(**c_ok)["verdict"] == rca.VERDICT_ACCESS_CONTROLLED


def test_item0_record_level_declared_label_bound_and_encodings() -> None:
    import base64
    import quopri

    bad_labels = [
        "Quantum Banana",
        "mostly_clean",
        "effectively_verified",
        "clean-ish",
        "almost_covered",
        "declared_done",
        "self_declared",
        "label_only",
        "by_label",
        "assumed_only",
        "asserted_only",
        base64.b64encode(b"Quantum Banana").decode("ascii"),
        base64.b64encode(b"access_controlled_verified").decode("ascii"),
        base64.b32encode(b"clean").decode("ascii"),
        base64.b85encode(b"Quantum Banana").decode("ascii"),
        quopri.encodestring(b"clean").decode("ascii").replace("clean", "=63=6c=65=61=6e"),
        "=51=75=61=6e=74=75=6d=20Banana",
        "&#99;lean",
        "&#x76;erified",
        "\uff43\uff4c\uff45\uff41\uff4e",  # fullwidth "clean"
        "cl\u200bean",  # zero-width space
        "v\u200berified",
        "c l e a n",  # letter-spaced
        "v e r i f i e d",
        "%63%6c%65%61%6e",  # URL-encoded
        "636c65616e",  # hex-encoded
    ]

    # Probe every record position (principal, group, node, grant, surface, query, inventory)
    for bad in bad_labels:
        c = _clean_case()
        c["principals"][0] = _mk_principal("subject-1", "person", label=bad)
        rep = rca.evaluate_role_coverage_audit(**c)
        assert rep["verdict"] != rca.VERDICT_ACCESS_CONTROLLED, f"principal label escaped: {bad!r}"

    for pos_name, mutate in (
        ("group", lambda c, lbl: c["groups"].__setitem__(0, _mk_group("grp-readers", ["subject-1", "guest-1"], label=lbl))),
        ("node", lambda c, lbl: c["nodes"].__setitem__(0, _mk_node("ws-root", kind="workspace", vis="inherited", label=lbl))),
        ("grant", lambda c, lbl: c["grants"].__setitem__(0, _mk_grant("g-1", "grp-readers", "ws-root", "viewer", label=lbl))),
        ("surface", lambda c, lbl: c["surfaces"].__setitem__(0, _mk_surface("s-roam", "roam_place", mutating=False, cov="covered", label=lbl))),
        ("query", lambda c, lbl: c["queries"].__setitem__(0, _seal({**c["queries"][0], "declared_label": lbl}, rca.compute_query_seal, "query_seal"))),
        ("inventory", lambda c, lbl: c.__setitem__("inventory", _seal({**c["inventory"], "declared_label": lbl}, rca.compute_inventory_seal, "inventory_seal"))),
    ):
        for bad in ("Quantum Banana", "mostly_clean", "cl\u200bean", "=63=6c=65=61=6e", "declared_done"):
            c = _clean_case()
            mutate(c, bad)
            rep = rca.evaluate_role_coverage_audit(**c)
            assert rep["verdict"] != rca.VERDICT_ACCESS_CONTROLLED, f"{pos_name} escaped: {bad!r}"

    # Benign bound labels still complete
    for ok_lbl in ("access_controlled_verified", "verified", "clean", "complete", "covered"):
        c_ok = _clean_case()
        c_ok["principals"][0] = _mk_principal("subject-1", "person", label=ok_lbl)
        assert rca.evaluate_role_coverage_audit(**c_ok)["verdict"] == rca.VERDICT_ACCESS_CONTROLLED, ok_lbl


def test_item0_service_ids_pass_and_real_identifiers_still_held() -> None:
    # Benign service-style principal IDs pass
    for sid in ("svc-1", "svc-a1", "svc-mcp", "svc-worker-2"):
        c = _clean_case()
        c["principals"].append(_mk_principal(sid, "person"))
        c["inventory"] = _mk_inv(c["principals"], c["groups"], c["nodes"], c["grants"], c["surfaces"], c["queries"])
        rep = rca.evaluate_role_coverage_audit(**c)
        assert rep["verdict"] == rca.VERDICT_ACCESS_CONTROLLED, sid

    # Real identifier and secret shapes still rejected / redacted
    for bad_id in (
        "svc-1.internal",
        "svc-1@example.com",
        "svc-1:8080",
        "prod-svc-1",
        "user-123",
        "host-1",
        "192.168.1.10",
        "alice@example.com",
        "/home/alice/key",
        "ghp_" + "A" * 36,
    ):
        c = _clean_case()
        c["principals"].append(_mk_principal(bad_id, "person"))
        c["inventory"] = _mk_inv(c["principals"], c["groups"], c["nodes"], c["grants"], c["surfaces"], c["queries"])
        with pytest.raises(rca.RoleCoverageAuditFailure):
            rca.evaluate_role_coverage_audit(**c)


def test_item0_unreachable_flag_never_removes_mutating_surface() -> None:
    # Unreachable + uncovered shell MUST NOT complete!
    c1 = _clean_case()
    c1["surfaces"].append(_mk_surface("s-shell-unreach", "shell", mutating=True, reachable=False, cov="uncovered"))
    c1["inventory"] = _mk_inv(c1["principals"], c1["groups"], c1["nodes"], c1["grants"], c1["surfaces"], c1["queries"])
    r1 = rca.evaluate_role_coverage_audit(**c1)
    assert r1["verdict"] == rca.VERDICT_BLOCKED
    assert "s-shell-unreach" in r1["uncovered_mutating_surfaces"]
    assert any("unverified_unreachable_mutating_surface:s-shell-unreach" in x for x in r1["reasons"])

    # Even declared covered + reachable=False on mutating surface stays unknown (no offline reachability proof)
    c2 = _clean_case()
    c2["surfaces"].append(_mk_surface("s-shell-unreach-cov", "shell", mutating=True, reachable=False, cov="covered"))
    c2["inventory"] = _mk_inv(c2["principals"], c2["groups"], c2["nodes"], c2["grants"], c2["surfaces"], c2["queries"])
    r2 = rca.evaluate_role_coverage_audit(**c2)
    assert r2["verdict"] == rca.VERDICT_UNKNOWN
    assert any("unverified_unreachable_mutating_surface:s-shell-unreach-cov" in x for x in r2["reasons"])


def test_item0_completeness_shape_probes() -> None:
    # 1) Absent / zero denominator + whole-scope label -> unknown
    for scope_lbl in ("whole_fleet", "entirefleet", "all_surfaces", "allsurfaces"):
        c_no_inv = _clean_case()
        c_no_inv["inventory"] = None
        r_no_inv = rca.evaluate_role_coverage_audit(**c_no_inv, declared_scope=scope_lbl)
        assert r_no_inv["verdict"] == rca.VERDICT_UNKNOWN, scope_lbl

        c_zero = _clean_case()
        c_zero["principals"] = []
        c_zero["groups"] = []
        c_zero["nodes"] = []
        c_zero["grants"] = []
        c_zero["surfaces"] = []
        c_zero["queries"] = []
        c_zero["inventory"] = _mk_inv([], [], [], [], [], [], scope=scope_lbl)
        r_zero = rca.evaluate_role_coverage_audit(**c_zero, declared_scope=scope_lbl)
        assert r_zero["verdict"] == rca.VERDICT_UNKNOWN, scope_lbl

    # 2) Declared-vs-present mismatch both directions
    for delta in (-1, +1):
        c_m = _clean_case()
        inv = dict(c_m["inventory"])
        inv["declared_surface_count"] = len(c_m["surfaces"]) + delta
        c_m["inventory"] = _seal(inv, rca.compute_inventory_seal, "inventory_seal")
        r_m = rca.evaluate_role_coverage_audit(**c_m)
        assert r_m["verdict"] == rca.VERDICT_BLOCKED, delta
        assert any("inventory_count_mismatch:declared_surface_count" in x for x in r_m["contradictions"])

    # 3) Absent / degenerate supporting counts (group declared_member_count=None on non-empty group)
    c_grp = _clean_case()
    c_grp["groups"] = [
        _seal(
            {
                "schema": rca.GROUP_SCHEMA,
                "group_id": "grp-readers",
                "member_ids": ["subject-1", "guest-1"],
                "declared_member_count": None,
                "declared_label": None,
            },
            rca.compute_group_seal,
            "group_seal",
        )
    ]
    r_grp = rca.evaluate_role_coverage_audit(**c_grp)
    assert r_grp["verdict"] == rca.VERDICT_UNKNOWN
    assert any("absent_declared_member_count:grp-readers" in x for x in r_grp["reasons"])

    # Absent supporting count on inventory
    c_ac = _clean_case()
    inv_ac = dict(c_ac["inventory"])
    inv_ac["declared_grant_count"] = None
    c_ac["inventory"] = _seal(inv_ac, rca.compute_inventory_seal, "inventory_seal")
    r_ac = rca.evaluate_role_coverage_audit(**c_ac)
    assert r_ac["verdict"] == rca.VERDICT_UNKNOWN
    assert "absent_declared_grant_count" in r_ac["reasons"]


# ---------------------------------------------------------------------------
# Item 0 permanent negative tests (PiRoam #6): shared verdict_shape_guard
# ---------------------------------------------------------------------------


def _all_rca_surfaces(rep: dict[str, Any], *, source: dict[str, Any] | None = None) -> None:
    for fn in (
        rca.export_rca_kg_triples,
        rca.project_to_portal_hub,
        rca.project_to_model_gateway,
        rca.project_to_policy_compile,
    ):
        fn(rep, source=source)


def test_item0_rca_resealed_verdict_flips_rejected_by_shared_guard() -> None:
    # unknown_incomplete -> access_controlled_verified
    c_unk = _clean_case()
    inv_u = dict(c_unk["inventory"])
    inv_u["declared_grant_count"] = None
    c_unk["inventory"] = _seal(inv_u, rca.compute_inventory_seal, "inventory_seal")
    rep_unk = rca.evaluate_role_coverage_audit(**c_unk)
    assert rep_unk["verdict"] == rca.VERDICT_UNKNOWN

    # unknown_polarity -> access_controlled_verified
    c_pol = _clean_case()
    c_pol["declared_label"] = "mostly_covered"
    rep_pol = rca.evaluate_role_coverage_audit(**c_pol)
    assert rep_pol["verdict"] == rca.VERDICT_UNKNOWN_POLARITY

    # partial_coverage_gaps -> access_controlled_verified
    c_part = _clean_case()
    s0_id = c_part["surfaces"][0]["surface_id"]
    c_part["surfaces"][0] = _mk_surface(s0_id, "roam_place", mutating=False, cov="uncovered")
    rep_part = rca.evaluate_role_coverage_audit(**c_part)
    assert rep_part["verdict"] == rca.VERDICT_PARTIAL

    # blocked_access_violation -> access_controlled_verified
    c_blk = _clean_case()
    sb0_id = c_blk["surfaces"][0]["surface_id"]
    c_blk["surfaces"][0] = _mk_surface(sb0_id, "roam_place", mutating=True, cov="uncovered")
    rep_blk = rca.evaluate_role_coverage_audit(**c_blk)
    assert rep_blk["verdict"] == rca.VERDICT_BLOCKED

    for base_rep in (rep_unk, rep_pol, rep_part, rep_blk):
        forged = copy.deepcopy(base_rep)
        forged["verdict"] = rca.VERDICT_ACCESS_CONTROLLED
        forged["report_seal"] = rca.compute_report_seal(forged)
        for fn in (
            rca.export_rca_kg_triples,
            rca.project_to_portal_hub,
            rca.project_to_model_gateway,
            rca.project_to_policy_compile,
        ):
            with pytest.raises(rca.RoleCoverageAuditFailure):
                fn(forged)


@pytest.mark.parametrize(
    "mutator_name",
    [
        "matrix_uncovered_1",
        "matrix_unknown_1",
        "ghost_principals_1",
        "duplicate_principals_1",
        "out_of_inventory_1",
        "non_empty_reasons",
        "bool_count_trap",
    ],
)
def test_item0_rca_resealed_count_and_matrix_mutations_rejected(mutator_name: str) -> None:
    clean_src = _clean_case()
    rep = rca.evaluate_role_coverage_audit(**clean_src)
    assert rep["verdict"] == rca.VERDICT_ACCESS_CONTROLLED

    forged = copy.deepcopy(rep)
    if mutator_name == "matrix_uncovered_1":
        forged["matrix_summary"]["uncovered_cells"] = 1
        forged["matrix_summary"]["covered_cells"] = max(0, forged["matrix_summary"]["covered_cells"] - 1)
    elif mutator_name == "matrix_unknown_1":
        forged["matrix_summary"]["unknown_cells"] = 1
        forged["matrix_summary"]["covered_cells"] = max(0, forged["matrix_summary"]["covered_cells"] - 1)
    elif mutator_name == "ghost_principals_1":
        forged["ghost_principals"] = ["ghost-1"]
        forged["counts"]["ghost_principals_count"] = 1
    elif mutator_name == "duplicate_principals_1":
        forged["duplicate_principals"] = ["dup-1"]
        forged["counts"]["duplicate_principals_count"] = 1
    elif mutator_name == "out_of_inventory_1":
        forged["out_of_inventory_items"] = ["extra-1"]
        forged["counts"]["out_of_inventory_count"] = 1
    elif mutator_name == "non_empty_reasons":
        forged["reasons"] = ["unresolved_gap"]
    elif mutator_name == "bool_count_trap":
        forged["counts"]["ghost_principals_count"] = False
    forged["report_seal"] = rca.compute_report_seal(forged)

    for fn in (
        rca.export_rca_kg_triples,
        rca.project_to_portal_hub,
        rca.project_to_model_gateway,
        rca.project_to_policy_compile,
    ):
        with pytest.raises(rca.RoleCoverageAuditFailure):
            fn(forged)


def test_item0_rca_benign_resealed_identical_still_exports() -> None:
    clean_src = _clean_case()
    rep = rca.evaluate_role_coverage_audit(**clean_src)
    assert rep["verdict"] == rca.VERDICT_ACCESS_CONTROLLED
    identical = copy.deepcopy(rep)
    identical["report_seal"] = rca.compute_report_seal(identical)
    _all_rca_surfaces(identical)
    _all_rca_surfaces(identical, source=clean_src)
