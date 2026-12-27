"""Core unit tests & full negative-test matrix for Pylibs #1 capability-metered execution."""

from __future__ import annotations

import copy
from pathlib import Path
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import capability_meter as cm  # noqa: E402

AS_OF = "2026-12-27T12:00:00Z"
T1 = "2026-12-27T11:30:00Z"
T2 = "2026-12-27T11:31:00Z"
STALE_T = "2026-12-20T00:00:00Z"
FUTURE_T = "2026-12-28T12:00:00Z"


def _surface(funcs: list[dict] | None = None, **kw) -> dict:
    if funcs is None:
        funcs = [
            {"name": "kg.lookup", "expected_return_type": "dict", "max_calls": 5},
            {"name": "math.score", "expected_return_type": "int", "max_calls": 5},
        ]
    return cm.build_external_surface(surface_id="surf-case-a", allowed_functions=funcs, **kw)


def _ev(
    eid: str,
    seq: int,
    fname: str,
    policy_hash: str,
    *,
    decision: str = "allow",
    payload=None,
    alloc: int = 100,
    ob: int = 64,
    rec: int = 2,
    ts: str = T1,
    suspended: bool = True,
    with_verdict: bool = True,
    ambient: bool = False,
) -> dict:
    if payload is None:
        payload = {"ok": True} if fname == "kg.lookup" else 42
    hv = (
        cm.build_host_verdict(
            event_id=eid,
            sequence=seq,
            function_name=fname,
            decision=decision,
            policy_hash=policy_hash,
            decided_by="host-gate-1",
            decided_at_utc=ts,
            reason="approved" if decision == "allow" else "policy_denied",
        )
        if with_verdict
        else None
    )
    return cm.build_event(
        event_id=eid,
        sequence=seq,
        function_name=fname,
        allocations=alloc,
        output_bytes=ob,
        recursion_depth=rec,
        timestamp_utc=ts,
        suspended=suspended,
        host_verdict=hv,
        resume_payload=payload,
        ambient_attempt=ambient,
    )


# ---------------------------------------------------------------------------
# 1. Core happy path, suspend/resume, undeclared/ambient block, fuel, ckpt
# ---------------------------------------------------------------------------


def test_core_metered_execution_suspend_fuel_and_checkpoint() -> None:
    pol = cm.validate_policy(None)
    ph = cm.compute_policy_hash(pol)
    surf = _surface()

    e1 = _ev("ev-1", 1, "kg.lookup", ph, ts=T1)
    e2 = _ev("ev-2", 2, "math.score", ph, ts=T2, payload=7)
    r_ok = cm.evaluate_capability_meter(
        session_id="sess-ok",
        surface="steering_inbox",
        fleet_id="fleet-gov-1",
        capability_id="cap-alpha",
        as_of_utc=AS_OF,
        external_surface=surf,
        events=[e1, e2],
        policy=pol,
    )
    assert r_ok["verdict"] == "completed_metered"
    assert r_ok["complete"] is True
    assert r_ok["partial"] is False
    assert r_ok["claim_blocked"] is False
    assert r_ok["fuel_used"] == {"calls": 2, "allocations": 200, "output_bytes": 128, "recursion": 2, "suspensions": 2}
    assert r_ok["checkpoint_out"]["checkpoint_seal"].startswith("cmck:")
    assert r_ok["absence_claimable"] is False

    # Valid checkpoint resume continues metering deterministically!
    e3 = _ev("ev-3", 3, "kg.lookup", ph, ts=T2)
    r_res = cm.evaluate_capability_meter(
        session_id="sess-ok",
        surface="steering_inbox",
        fleet_id="fleet-gov-1",
        capability_id="cap-alpha",
        as_of_utc=AS_OF,
        external_surface=surf,
        events=[e3],
        checkpoint=r_ok["checkpoint_out"],
        policy=pol,
    )
    assert r_res["verdict"] == "completed_metered"
    assert r_res["fuel_used"]["calls"] == 3
    assert r_res["fuel_used"]["suspensions"] == 3

    # Undeclared external call blocks immediately.
    e_und = _ev("ev-und", 1, "tool.undeclared", ph)
    r_und = cm.evaluate_capability_meter(
        session_id="sess-und",
        surface="confinement",
        as_of_utc=AS_OF,
        external_surface=surf,
        events=[e_und],
        policy=pol,
    )
    assert r_und["verdict"] == "blocked_undeclared_call"
    assert r_und["partial"] is True
    assert r_und["claim_blocked"] is True

    # Ambient FS/network/env attempt blocks immediately.
    for amb_name in ("fs.read", "net.fetch", "env.get", "subprocess.run"):
        r_amb = cm.evaluate_capability_meter(
            session_id="sess-amb",
            surface="confinement",
            as_of_utc=AS_OF,
            external_surface=surf,
            events=[_ev("ev-amb", 1, amb_name, ph)],
            policy=pol,
        )
        assert r_amb["verdict"] == "blocked_ambient_access"
        assert r_amb["claim_blocked"] is True

    # Missing host verdict or skipped suspension blocks.
    r_nov = cm.evaluate_capability_meter(
        session_id="sess-nov",
        surface="steering_inbox",
        as_of_utc=AS_OF,
        external_surface=surf,
        events=[_ev("ev-nov", 1, "kg.lookup", ph, with_verdict=False)],
        policy=pol,
    )
    assert r_nov["verdict"] == "blocked_missing_host_verdict"

    r_skipsusp = cm.evaluate_capability_meter(
        session_id="sess-ss",
        surface="steering_inbox",
        as_of_utc=AS_OF,
        external_surface=surf,
        events=[_ev("ev-ss", 1, "kg.lookup", ph, suspended=False)],
        policy=pol,
    )
    assert r_skipsusp["verdict"] == "blocked_missing_host_verdict"

    # Fuel exhaustion & suspension overflow halt partial, never silent continue.
    pol_tight = cm.validate_policy({"max_calls": 1, "max_suspensions": 1})
    ph_t = cm.compute_policy_hash(pol_tight)
    r_fuel = cm.evaluate_capability_meter(
        session_id="sess-fuel",
        surface="step_budget",
        as_of_utc=AS_OF,
        external_surface=surf,
        events=[_ev("ev-1", 1, "kg.lookup", ph_t), _ev("ev-2", 2, "math.score", ph_t)],
        policy=pol_tight,
    )
    assert r_fuel["verdict"] == "halted_suspension_overflow"
    assert r_fuel["partial"] is True
    assert "calls" in r_fuel["fuel_exhausted_dimensions"]

    pol_alloc = cm.validate_policy({"max_allocations": 50})
    ph_a = cm.compute_policy_hash(pol_alloc)
    r_alloc = cm.evaluate_capability_meter(
        session_id="sess-alloc",
        surface="step_budget",
        as_of_utc=AS_OF,
        external_surface=surf,
        events=[_ev("ev-1", 1, "kg.lookup", ph_a, alloc=100)],
        policy=pol_alloc,
    )
    assert r_alloc["verdict"] == "halted_fuel_exhausted"
    assert r_alloc["fuel_exhausted_dimensions"] == ["allocations"]

    # Wrong resume return type blocks!
    r_badret = cm.evaluate_capability_meter(
        session_id="sess-br",
        surface="steering_inbox",
        as_of_utc=AS_OF,
        external_surface=surf,
        events=[_ev("ev-1", 1, "math.score", ph, payload=True)],  # bool is NOT strict int!
        policy=pol,
    )
    assert r_badret["verdict"] == "blocked_invalid_resume_return"


# ---------------------------------------------------------------------------
# 2. Missing / empty / null at every level & empty allowlist = deny-all
# ---------------------------------------------------------------------------


def test_missing_empty_null_and_deny_all() -> None:
    r_empty = cm.evaluate_capability_meter()
    assert r_empty["verdict"] == "incomplete"
    assert r_empty["complete"] is False
    assert r_empty["claim_blocked"] is True
    assert r_empty["absence_claimable"] is False

    pol = cm.validate_policy(None)
    ph = cm.compute_policy_hash(pol)
    deny_surf = cm.build_external_surface(surface_id="empty-surf", allowed_functions=[])
    r_deny = cm.evaluate_capability_meter(
        session_id="sess-da",
        surface="confinement",
        as_of_utc=AS_OF,
        external_surface=deny_surf,
        events=[_ev("ev-1", 1, "kg.lookup", ph)],
        policy=pol,
    )
    assert r_deny["deny_all"] is True
    assert r_deny["verdict"] == "blocked_undeclared_call"

    # Unsealed event record -> incomplete, never completed_metered.
    unsealed_ev = _ev("ev-u", 1, "kg.lookup", ph)
    del unsealed_ev["suspension_seal"]
    r_ue = cm.evaluate_capability_meter(
        session_id="sess-ue",
        surface="steering_inbox",
        as_of_utc=AS_OF,
        external_surface=_surface(),
        events=[unsealed_ev],
        policy=pol,
    )
    assert r_ue["verdict"] == "incomplete"
    assert r_ue["denominator"]["unsealed_event_count"] == 1


# ---------------------------------------------------------------------------
# 3. Type coercion, non-finite floats, huge bounds, policy flips
# ---------------------------------------------------------------------------


def test_type_coercion_non_finite_and_policy_flips_blocked() -> None:
    for bad_k in (
        "allow_undeclared",
        "allow_ambient",
        "skip_suspend",
        "skip_fuel",
        "trust_label",
        "ignore_checkpoint_policy",
        "auto_resume",
    ):
        with pytest.raises(cm.CapabilityMeterFailure, match="policy_floor_violation"):
            cm.validate_policy({bad_k: True})
        with pytest.raises(cm.CapabilityMeterFailure, match="type_error"):
            cm.validate_policy({bad_k: "false"})
    with pytest.raises(cm.CapabilityMeterFailure, match="unknown_policy_key"):
        cm.validate_policy({"bypass_meter": True})
    with pytest.raises(cm.CapabilityMeterFailure, match="null_policy_field"):
        cm.validate_policy({"max_calls": None})
    with pytest.raises(cm.CapabilityMeterFailure, match="type_error"):
        cm.validate_policy({"max_calls": True})
    for bad_bound in (0, -5, 10**400, 3.5):
        with pytest.raises(cm.CapabilityMeterFailure):
            cm.validate_policy({"max_calls": bad_bound})

    with pytest.raises(cm.CapabilityMeterFailure, match="non_finite_json"):
        cm.strict_loads('{"x": NaN}')
    with pytest.raises(cm.CapabilityMeterFailure, match="non_finite_json"):
        cm.strict_loads('{"x": Infinity}')
    with pytest.raises(cm.CapabilityMeterFailure, match="duplicate_json_key"):
        cm.strict_loads('{"a": 1, "a": 2}')

    pol = cm.validate_policy(None)
    ph = cm.compute_policy_hash(pol)
    for bad_nf in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(cm.CapabilityMeterFailure, match="non_finite_value"):
            _ev("ev-nf", 1, "kg.lookup", ph, payload={"v": bad_nf})

    with pytest.raises(cm.CapabilityMeterFailure, match="invalid_timestamp"):
        _ev("ev-ts", 1, "kg.lookup", ph, ts=12345)
    with pytest.raises(cm.CapabilityMeterFailure, match="invalid_identifier"):
        _ev("bad id", 1, "kg.lookup", ph)
    with pytest.raises(cm.CapabilityMeterFailure, match="unknown_key"):
        bad_ev = _ev("ev-k", 1, "kg.lookup", ph)
        bad_ev["fuel_used"] = {"calls": 0}
        cm.evaluate_capability_meter(
            session_id="s1",
            surface="step_budget",
            as_of_utc=AS_OF,
            external_surface=_surface(),
            events=[bad_ev],
            policy=pol,
        )


# ---------------------------------------------------------------------------
# 4. Label trust, checkpoint replay, forgery, denominator abuse
# ---------------------------------------------------------------------------


def test_label_trust_checkpoint_replay_forgery_and_denominator_abuse() -> None:
    pol = cm.validate_policy(None)
    ph = cm.compute_policy_hash(pol)

    # Wide / ambient-risk surface labelled "sandboxed" -> elevated_by_shape + contradiction named!
    wide_surf = _surface(
        funcs=[{"name": f"tool.fn{i}", "expected_return_type": "dict"} for i in range(9)],
        declared_label="sandboxed",
        declared_scope="whole_fleet",
    )
    r_wide = cm.evaluate_capability_meter(
        session_id="sess-wide",
        surface="confinement",
        as_of_utc=AS_OF,
        external_surface=wide_surf,
        events=[_ev("ev-1", 1, "tool.fn0", ph, payload={"ok": True})],
        policy=pol,
    )
    assert r_wide["elevated_by_shape"] is True
    assert r_wide["surface_shape"] == "elevated_by_shape"
    assert r_wide["fleet_wide_verified"] is False
    assert r_wide["label_contradicts_shape"] is True
    assert "favourable_label_sandboxed_contradicts_elevated_surface" in r_wide["contradictions"]
    assert "subset_presented_as_fleet_whole" in r_wide["contradictions"]

    # Checkpoint replay / cross-policy / cross-surface / stale / future refused!
    surf = _surface()
    r_base = cm.evaluate_capability_meter(
        session_id="sess-ck",
        surface="steering_inbox",
        capability_id="cap-a",
        as_of_utc=AS_OF,
        external_surface=surf,
        events=[_ev("ev-1", 1, "kg.lookup", ph)],
        policy=pol,
    )
    ckpt = r_base["checkpoint_out"]
    # Replaying sequence 1 <= checkpoint sequence 1 refused!
    r_replay = cm.evaluate_capability_meter(
        session_id="sess-ck",
        surface="steering_inbox",
        capability_id="cap-a",
        as_of_utc=AS_OF,
        external_surface=surf,
        events=[_ev("ev-1r", 1, "kg.lookup", ph)],
        checkpoint=ckpt,
        policy=pol,
    )
    assert r_replay["verdict"] == "blocked_checkpoint_mismatch"

    # Cross-policy resume refused!
    pol2 = cm.validate_policy({"max_calls": 10})
    ph2 = cm.compute_policy_hash(pol2)
    r_xpol = cm.evaluate_capability_meter(
        session_id="sess-ck",
        surface="steering_inbox",
        capability_id="cap-a",
        as_of_utc=AS_OF,
        external_surface=surf,
        events=[_ev("ev-2", 2, "kg.lookup", ph2)],
        checkpoint=ckpt,
        policy=pol2,
    )
    assert r_xpol["verdict"] == "blocked_checkpoint_mismatch"
    assert "checkpoint_policy_hash_mismatch" in r_xpol["reasons"]

    # Cross-surface resume refused!
    r_xsurf = cm.evaluate_capability_meter(
        session_id="sess-ck",
        surface="step_budget",
        capability_id="cap-a",
        as_of_utc=AS_OF,
        external_surface=surf,
        events=[_ev("ev-2", 2, "kg.lookup", ph)],
        checkpoint=ckpt,
        policy=pol,
    )
    assert r_xsurf["verdict"] == "blocked_checkpoint_mismatch"

    # Stale event record reads stale_record; future event raises future_timestamp.
    r_stale = cm.evaluate_capability_meter(
        session_id="sess-st",
        surface="steering_inbox",
        as_of_utc=AS_OF,
        external_surface=surf,
        events=[_ev("ev-1", 1, "kg.lookup", ph, ts=STALE_T)],
        policy=pol,
    )
    assert r_stale["verdict"] == "stale_record"

    with pytest.raises(cm.CapabilityMeterFailure, match="future_timestamp"):
        cm.evaluate_capability_meter(
            session_id="sess-fut",
            surface="steering_inbox",
            as_of_utc=AS_OF,
            external_surface=surf,
            events=[_ev("ev-1", 1, "kg.lookup", ph, ts=FUTURE_T)],
            policy=pol,
        )

    # Duplicate event IDs rejected.
    with pytest.raises(cm.CapabilityMeterFailure, match="duplicate_event_id"):
        cm.evaluate_capability_meter(
            session_id="sess-dup",
            surface="steering_inbox",
            as_of_utc=AS_OF,
            external_surface=surf,
            events=[_ev("ev-1", 1, "kg.lookup", ph), _ev("EV_1", 2, "kg.lookup", ph)],
            policy=pol,
        )

    # Missing seal on KG export raises CapabilityMeterFailure (never raw KeyError).
    with pytest.raises(cm.CapabilityMeterFailure, match="missing_report_fields"):
        cm.export_capability_meter_kg_triples({"session_id": "x"})

    # No-source verify & full source verify.
    assert cm.verify_capability_meter_evaluation(r_base)["verification_mode"] == "unverifiable_no_source_records"
    assert (
        cm.verify_capability_meter_evaluation(
            r_base,
            session_id="sess-ck",
            surface="steering_inbox",
            capability_id="cap-a",
            as_of_utc=AS_OF,
            external_surface=surf,
            events=[_ev("ev-1", 1, "kg.lookup", ph)],
            policy=pol,
        )["verified"]
        is True
    )

    # Re-sealed forged verdict / fuel / denominator / unknown key / absence=true rejected on ALL no-source surfaces!
    for mut in (
        lambda r: r.update({"verdict": "halted_fuel_exhausted"}),
        lambda r: r["fuel_used"].update({"calls": 0}),
        lambda r: r["denominator"].update({"allowed_count": 99}),
        lambda r: r.update({"absence_claimable": True}),
        lambda r: r.update({"allow_ambient": True}),
    ):
        forged = copy.deepcopy(r_base)
        mut(forged)
        forged["evaluation_seal"] = cm.compute_evaluation_seal(forged)
        for fn in (
            cm.verify_capability_meter_evaluation,
            cm.export_capability_meter_kg_triples,
            cm.project_to_steering_inbox,
            cm.project_to_step_budget,
            cm.project_to_confinement,
        ):
            with pytest.raises(cm.CapabilityMeterFailure):
                fn(forged)


def test_determinism_boundary_floor_and_card_parity() -> None:
    pol = cm.validate_policy({"max_calls": 1, "max_suspensions": 1, "max_record_age_seconds": cm.MAX_RECORD_AGE_FLOOR})
    ph = cm.compute_policy_hash(pol)
    boundary_ts = "2026-12-27T11:59:00Z"  # exactly 60s old == MAX_RECORD_AGE_FLOOR
    s1 = cm.build_external_surface(
        surface_id="surf-det",
        allowed_functions=[
            {"name": "b.tool", "expected_return_type": "int"},
            {"name": "a.tool", "expected_return_type": "dict"},
        ],
    )
    s2 = cm.build_external_surface(
        surface_id="surf-det",
        allowed_functions=[
            {"name": "a.tool", "expected_return_type": "dict"},
            {"name": "b.tool", "expected_return_type": "int"},
        ],
    )
    ev = _ev("ev-b1", 1, "a.tool", ph, ts=boundary_ts, payload={"ok": True})
    r1 = cm.evaluate_capability_meter(session_id="sess-b", surface="step_budget", as_of_utc=AS_OF, external_surface=s1, events=[ev], policy=pol)
    r2 = cm.evaluate_capability_meter(session_id="sess-b", surface="step_budget", as_of_utc=AS_OF, external_surface=s2, events=[ev], policy=pol)
    assert r1["verdict"] == "completed_metered"
    assert r1["evaluation_seal"] == r2["evaluation_seal"]

    c_a = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c_b = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c_a == c_b
    for marker in (
        "_compose.capability_meter",
        "blocked_undeclared_call",
        "live_monty_interpreter_runtime",
        "live_os_syscall_sandbox",
        "live_mcp_tool_interceptor",
        "missing_sequence_count",
        "expected_span_count",
        "checkpoint_out",
        "elevated_by_shape",
    ):
        assert marker in c_a


# ---------------------------------------------------------------------------
# 5. Pylibs #2 Item 0 regression tests (sequence gaps, ambient variants, minors)
# ---------------------------------------------------------------------------


def test_item0_sequence_gaps_never_completed_and_reseal_rejected() -> None:
    pol = cm.validate_policy(None)
    ph = cm.compute_policy_hash(pol)
    surf = _surface()

    gap_cases = [
        ("gap-1-99", [_ev("e1", 1, "kg.lookup", ph, ts=T1), _ev("e99", 99, "math.score", ph, ts=T2, payload=7)], None, 97, 99),
        ("gap-lone-50", [_ev("e50", 50, "kg.lookup", ph, ts=T1)], None, 49, 50),
        ("gap-before-end", [_ev("e1", 1, "kg.lookup", ph, ts=T1), _ev("e2", 2, "math.score", ph, ts=T2, payload=1), _ev("e5", 5, "kg.lookup", ph, ts=T2)], None, 2, 5),
        ("gap-trailing-end", [_ev("e1", 1, "kg.lookup", ph, ts=T1), _ev("e2", 2, "math.score", ph, ts=T2, payload=1)], 5, 3, 5),
    ]
    for sid, evs, end_seq, exp_missing, exp_span in gap_cases:
        rep = cm.evaluate_capability_meter(
            session_id=sid,
            surface="steering_inbox",
            as_of_utc=AS_OF,
            external_surface=surf,
            events=evs,
            policy=pol,
            expected_end_sequence=end_seq,
        )
        assert rep["verdict"] == "incomplete", sid
        assert rep["complete"] is False
        assert rep["partial"] is True
        assert rep["claim_blocked"] is True
        assert rep["absence_claimable"] is False
        assert rep["denominator"]["missing_sequence_count"] == exp_missing
        assert rep["denominator"]["expected_span_count"] == exp_span
        assert "sequence_gap_detected" in rep["reasons"]
        if end_seq is not None:
            assert "trailing_sequence_gap" in rep["reasons"]

        # KG export & projections preserve incomplete + gap counts verbatim.
        kg = cm.export_capability_meter_kg_triples(rep)
        triples = kg["triples"]
        assert any(t["predicate"] == "capmeter_verdict" and t["object"] == "incomplete" for t in triples)
        assert any(t["predicate"] == "capmeter_missing_sequence_count" and t["object"] == str(exp_missing) for t in triples)
        assert any(t["predicate"] == "capmeter_expected_span_count" and t["object"] == str(exp_span) for t in triples)
        si = cm.project_to_steering_inbox(rep)
        assert si["verdict"] == "incomplete"
        assert si["all_calls_mediated"] is False
        assert si["missing_sequence_count"] == exp_missing
        sb = cm.project_to_step_budget(rep)
        assert sb["verdict"] == "incomplete"
        assert sb["missing_sequence_count"] == exp_missing
        cf = cm.project_to_confinement(rep)
        assert cf["verdict"] == "incomplete"

        # Re-sealed forged gap report claiming completed_metered or zero gaps is rejected everywhere.
        for mut in (
            lambda r: r.update({"verdict": "completed_metered", "partial": False, "complete": True, "claim_blocked": False}),
            lambda r: r["denominator"].update({"missing_sequence_count": 0, "expected_span_count": len(r["event_audits"])}),
            lambda r: r.update({"sequence_gaps": []}),
        ):
            forged = copy.deepcopy(rep)
            mut(forged)
            forged["evaluation_seal"] = cm.compute_evaluation_seal(forged)
            for fn in (
                cm.verify_capability_meter_evaluation,
                cm.export_capability_meter_kg_triples,
                cm.project_to_steering_inbox,
                cm.project_to_step_budget,
                cm.project_to_confinement,
            ):
                with pytest.raises(cm.CapabilityMeterFailure):
                    fn(forged)


def test_item0_ambient_classifier_variants_blocked_despite_safe_labels() -> None:
    pol = cm.validate_policy(None)
    ph = cm.compute_policy_hash(pol)
    variants = (
        "network.fetch",
        "tool.shell",
        "NETWORK_FETCH",
        "TOOL_SHELL",
        "network-fetch",
        "tool-shell",
        "networkFetch",
        "toolShell",
        "Network.Fetch",
        "Tool.Shell",
        "fs_read",
        "env_get",
        "subprocess_run",
        "bash.exec",
        "powershell.run",
    )
    for fname in variants:
        surf = _surface(
            funcs=[{"name": fname, "expected_return_type": "dict", "ambient_risk": False}],
            declared_label="sandboxed",
        )
        rep = cm.evaluate_capability_meter(
            session_id=f"sess-amb-{fname.replace('.', '-').replace('_', '-')}",
            surface="confinement",
            as_of_utc=AS_OF,
            external_surface=surf,
            events=[_ev("ev-amb-1", 1, fname, ph, payload={"ok": True})],
            policy=pol,
        )
        assert rep["surface_shape"] == "elevated_by_shape", fname
        assert rep["elevated_by_shape"] is True, fname
        assert fname in rep["ambient_functions_declared"], fname
        assert rep["label_contradicts_shape"] is True, fname
        assert rep["verdict"] == "blocked_ambient_access", fname
        assert rep["complete"] is False, fname
        assert rep["claim_blocked"] is True, fname
        assert rep["checkpoint_out"] is None, fname
        assert rep["absence_claimable"] is False, fname


def test_item0_minors_deny_all_no_checkpoint_and_wide_honest_documented() -> None:
    pol = cm.validate_policy(None)
    ph = cm.compute_policy_hash(pol)

    # deny_all + blocked verdict withholds checkpoint_out.
    deny_surf = cm.build_external_surface(surface_id="empty-deny-surf", allowed_functions=[])
    r_deny = cm.evaluate_capability_meter(
        session_id="sess-deny-no-ckpt",
        surface="confinement",
        as_of_utc=AS_OF,
        external_surface=deny_surf,
        events=[_ev("ev-d1", 1, "kg.lookup", ph)],
        policy=pol,
    )
    assert r_deny["deny_all"] is True
    assert r_deny["verdict"] == "blocked_undeclared_call"
    assert r_deny["checkpoint_out"] is None

    # Re-sealed blocked/deny_all report carrying a forged checkpoint_out is rejected.
    r_ok = cm.evaluate_capability_meter(
        session_id="sess-ok-ckpt",
        surface="steering_inbox",
        as_of_utc=AS_OF,
        external_surface=_surface(),
        events=[_ev("ev-1", 1, "kg.lookup", ph)],
        policy=pol,
    )
    forged_deny = copy.deepcopy(r_deny)
    forged_deny["checkpoint_out"] = r_ok["checkpoint_out"]
    forged_deny["evaluation_seal"] = cm.compute_evaluation_seal(forged_deny)
    with pytest.raises(cm.CapabilityMeterFailure, match="rederivation_mismatch"):
        cm.verify_capability_meter_evaluation(forged_deny)

    # Wide surface with honest host-approved non-ambient events completes with contradiction named.
    wide_surf = _surface(
        funcs=[{"name": f"tool.fn{i}", "expected_return_type": "dict"} for i in range(9)],
        declared_label="sandboxed",
    )
    r_wide = cm.evaluate_capability_meter(
        session_id="sess-wide-honest",
        surface="confinement",
        as_of_utc=AS_OF,
        external_surface=wide_surf,
        events=[_ev("ev-w1", 1, "tool.fn0", ph, payload={"ok": True})],
        policy=pol,
    )
    assert r_wide["verdict"] == "completed_metered"
    assert r_wide["elevated_by_shape"] is True
    assert r_wide["label_contradicts_shape"] is True
    assert "favourable_label_sandboxed_contradicts_elevated_surface" in r_wide["contradictions"]
    assert any("Wide/elevated declared surfaces" in lim for lim in r_wide["limitations"])
