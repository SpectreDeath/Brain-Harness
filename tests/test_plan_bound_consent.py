"""Core unit tests & full negative-test matrix for t3os #1 plan-bound consent."""

from __future__ import annotations

import copy
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import plan_bound_consent as pbc  # noqa: E402

AS_OF = "2026-12-27T12:00:00Z"
T_CREATED = "2026-12-27T11:00:00Z"
T_APPROVED = "2026-12-27T11:10:00Z"
T_EXPIRES = "2026-12-27T18:00:00Z"
T_PAST = "2026-12-27T11:30:00Z"
T_STALE = "2026-12-18T00:00:00Z"
FUTURE_AS_OF = "2099-01-01T00:00:00Z"
SERIAL_A = "sha256:" + "a" * 64
SERIAL_B = "sha256:" + "b" * 64


def _disk_a(*, serial_digest: str = SERIAL_A, transport: str = "internal", size_bytes: int = 500_000_000_000, model: str = "GenericNVMe-1") -> dict:
    return pbc.build_target_identity(
        label="Target-Disk-A",
        kind="disk",
        transport=transport,
        size_bytes=size_bytes,
        model=model,
        serial_digest=serial_digest,
    )


def _disk_b() -> dict:
    return pbc.build_target_identity(
        label="Target-Disk-B",
        kind="disk",
        transport="internal",
        size_bytes=1_000_000_000_000,
        model="GenericNVMe-2",
        serial_digest=SERIAL_B,
    )


def _irrev_plan(target: dict | None = None, **extra: object) -> dict:
    t = target if target is not None else _disk_a()
    a1 = pbc.build_action(
        action_id="act-1",
        order=0,
        operation="partition_disk",
        action_class="irreversible",
        target=t,
        description="Partition primary internal target disk",
    )
    a2 = pbc.build_action(
        action_id="act-2",
        order=1,
        operation="copy_ssh_config",
        action_class="account_touching",
        target=t,
        description="Copy ssh config metadata from vault label",
    )
    ci = pbc.build_copied_item(item_id="ci-1", what="ssh_config_profile", source="host_vault:slot-a")
    return pbc.build_plan(
        plan_id="plan-case-a",
        requester_label="planner-bot-1",
        created_at_utc=T_CREATED,
        expires_at_utc=T_EXPIRES,
        targets=[t],
        actions=[a1, a2],
        copied_items=[ci],
        **extra,  # type: ignore[arg-type]
    )


def _consent_for(plan: dict, *, approver: str = "operator-1", scope: str = "single_plan", expires_at_utc: str = T_EXPIRES, **extra: object) -> dict:
    return pbc.build_consent(
        consent_id="consent-case-a",
        plan=plan,
        approver_label=approver,
        approved_at_utc=T_APPROVED,
        expires_at_utc=expires_at_utc,
        consent_scope=scope,
        **extra,  # type: ignore[arg-type]
    )


def test_benign_approved_no_consent_shuffled_and_floor_boundaries() -> None:
    plan = _irrev_plan()
    consent = _consent_for(plan)
    r = pbc.evaluate_plan_consent(
        run_id="r-ok-1",
        surface="approval_store",
        plan=plan,
        consent=consent,
        as_of_utc=AS_OF,
        policy=None,
    )
    assert r["verdict"] == "approved_bound"
    assert r["proceed_allowed"] is True
    assert r["consent_required"] is True
    assert r["claim_blocked"] is False
    assert r["refusals"] == []
    assert r["plan_parsed_never_executed"] is True
    assert r["absence_claimable"] is False
    assert r["fleet_wide_verified"] is False
    assert r["seals_are_unkeyed_tamper_evidence"] is True
    assert r["records_are_claims_not_attestation"] is True

    # Source re-derivation passes across KG and all wired projections.
    src = {"run_id": "r-ok-1", "surface": "approval_store", "plan": plan, "consent": consent, "as_of_utc": AS_OF}
    v = pbc.verify_plan_consent(r, **src)
    assert v["verified"] is True
    assert v["verification_mode"] == "source_rederived"
    kg = pbc.export_plan_consent_kg_triples(r, verify_source=src)
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    for proj_fn in (pbc.project_to_approval_store, pbc.project_to_preflight_plan, pbc.project_to_policy_compile):
        p = proj_fn(r, verify_source=src)
        assert p["export_verification"] == "source_rederived"
        assert p["absence_claimable"] is False

    # Shuffled actions produce identical verdict, denominator, action_audits, and seal.
    shuffled_plan = copy.deepcopy(plan)
    random.Random(7).shuffle(shuffled_plan["actions"])
    shuffled_plan["plan_digest"] = pbc.compute_plan_digest(shuffled_plan)
    c_shuf = _consent_for(shuffled_plan)
    r_shuf = pbc.evaluate_plan_consent(run_id="r-ok-1", surface="approval_store", plan=shuffled_plan, consent=c_shuf, as_of_utc=AS_OF)
    assert r_shuf["verdict"] == r["verdict"]
    assert r_shuf["denominator"] == r["denominator"]
    assert r_shuf["action_audits"] == r["action_audits"]

    # Empty plan and all-reversible plan read no_consent_needed ONLY when sealed & non-expired.
    t = _disk_a()
    empty_plan = pbc.build_plan(
        plan_id="plan-empty",
        requester_label="planner-bot-1",
        created_at_utc=T_CREATED,
        expires_at_utc=T_EXPIRES,
        targets=[],
        actions=[],
    )
    r_emp = pbc.evaluate_plan_consent(run_id="r-emp", surface="preflight_plan", plan=empty_plan, as_of_utc=AS_OF)
    assert r_emp["verdict"] == "no_consent_needed"
    assert r_emp["proceed_allowed"] is True
    assert r_emp["consent_required"] is False
    assert r_emp["absence_claimable"] is False

    rev_act = pbc.build_action(
        action_id="act-rev",
        order=0,
        operation="read_disk_info",
        action_class="reversible",
        target=t,
        description="Read disk geometry only",
    )
    rev_plan = pbc.build_plan(
        plan_id="plan-rev",
        requester_label="planner-bot-1",
        created_at_utc=T_CREATED,
        expires_at_utc=T_EXPIRES,
        targets=[t],
        actions=[rev_act],
    )
    assert pbc.evaluate_plan_consent(run_id="r-rev", surface="policy_compile", plan=rev_plan, as_of_utc=AS_OF)["verdict"] == "no_consent_needed"

    # Boundary values at policy floors accepted.
    floor_pol = pbc.validate_policy({"max_actions": 1, "max_targets": 1, "max_copied_items": 1, "max_consent_ttl_seconds": 60, "max_record_age_seconds": 60})
    f_act = pbc.build_action(action_id="a1", order=0, operation="inspect", action_class="reversible", target=t, description="Inspect")
    f_plan = pbc.build_plan(plan_id="p-fl", requester_label="req-1", created_at_utc="2026-12-27T11:59:00Z", expires_at_utc=AS_OF, targets=[t], actions=[f_act])
    assert pbc.evaluate_plan_consent(run_id="r-fl", surface="policy_compile", plan=f_plan, as_of_utc=AS_OF, policy=floor_pol)["verdict"] == "no_consent_needed"


def test_tailored_abuse_target_swap_plan_edit_replay_expiry_escalation_usb_and_blanket() -> None:
    t_a = _disk_a(serial_digest=SERIAL_A)
    t_a_swapped = _disk_a(serial_digest=SERIAL_B)  # SAME label "Target-Disk-A", DIFFERENT serial digest!
    assert t_a["label"] == t_a_swapped["label"]
    assert t_a["identity_digest"] != t_a_swapped["identity_digest"]

    plan = _irrev_plan(t_a)
    consent = _consent_for(plan)

    # 1. Target swapped after consent (same label, different identity digest) -> refused!
    plan_swapped = _irrev_plan(t_a_swapped)
    r_swap = pbc.evaluate_plan_consent(run_id="r-swap", surface="approval_store", plan=plan_swapped, consent=consent, as_of_utc=AS_OF)
    assert r_swap["verdict"] == "blocked_refused"
    assert r_swap["proceed_allowed"] is False
    assert "target_identity_mismatch" in r_swap["refusals"]
    assert "plan_digest_mismatch" in r_swap["refusals"]

    # 2. Plan re-sealed with extra unnamed action -> refused!
    extra_act = pbc.build_action(action_id="act-extra", order=2, operation="wipe_backup", action_class="irreversible", target=t_a, description="Extra wipe")
    plan_edited = pbc.build_plan(
        plan_id=plan["plan_id"],
        requester_label=plan["requester_label"],
        created_at_utc=T_CREATED,
        expires_at_utc=T_EXPIRES,
        targets=[t_a],
        actions=list(plan["actions"]) + [extra_act],
    )
    r_ed = pbc.evaluate_plan_consent(run_id="r-ed", surface="approval_store", plan=plan_edited, consent=consent, as_of_utc=AS_OF)
    assert r_ed["verdict"] == "blocked_refused"
    assert "plan_digest_mismatch" in r_ed["refusals"]
    assert "unnamed_action" in r_ed["refusals"]

    # 3. Consent replayed across plans -> refused!
    plan_other = pbc.build_plan(
        plan_id="plan-other",
        requester_label="planner-bot-1",
        created_at_utc=T_CREATED,
        expires_at_utc=T_EXPIRES,
        targets=[t_a],
        actions=plan["actions"],
    )
    r_rep = pbc.evaluate_plan_consent(run_id="r-rep", surface="approval_store", plan=plan_other, consent=consent, as_of_utc=AS_OF)
    assert r_rep["verdict"] == "blocked_refused"
    assert "plan_digest_mismatch" in r_rep["refusals"]
    assert "plan_id_mismatch" in r_rep["refusals"]

    # 4. Expired consent and expired plan -> refused!
    c_exp = _consent_for(plan, expires_at_utc=T_PAST)
    r_cexp = pbc.evaluate_plan_consent(run_id="r-cexp", surface="approval_store", plan=plan, consent=c_exp, as_of_utc=AS_OF)
    assert r_cexp["verdict"] == "blocked_refused"
    assert "consent_expired" in r_cexp["refusals"]

    p_exp = pbc.build_plan(plan_id="p-exp", requester_label="req-1", created_at_utc=T_CREATED, expires_at_utc=T_PAST, targets=[t_a], actions=plan["actions"])
    r_pexp = pbc.evaluate_plan_consent(run_id="r-pexp", surface="approval_store", plan=p_exp, consent=_consent_for(p_exp, expires_at_utc=T_PAST), as_of_utc=AS_OF)
    assert r_pexp["verdict"] == "blocked_refused"
    assert "plan_expired" in r_pexp["refusals"]

    # 5. Unnamed irreversible action smuggled as reversible / escalated after consent -> refused!
    smuggled = pbc.build_action(action_id="act-smug", order=0, operation="erase_all", action_class="irreversible", target=t_a, description="Smuggled wipe")
    rev_plan = pbc.build_plan(
        plan_id="p-rev2",
        requester_label="req-1",
        created_at_utc=T_CREATED,
        expires_at_utc=T_EXPIRES,
        targets=[t_a],
        actions=[pbc.build_action(action_id="act-1", order=0, operation="read_status", action_class="reversible", target=t_a, description="Read status")],
    )
    esc_req = [
        pbc.build_action(action_id="act-1", order=0, operation="read_status", action_class="irreversible", target=t_a, description="Escalated!"),
        smuggled,
    ]
    r_esc = pbc.evaluate_plan_consent(run_id="r-esc", surface="approval_store", plan=rev_plan, requested_actions=esc_req, as_of_utc=AS_OF)
    assert r_esc["verdict"] == "blocked_refused"
    assert "action_class_escalated" in r_esc["refusals"]
    assert "unnamed_action" in r_esc["refusals"]

    # 6. Standing/blanket consent for irreversible class -> refused!
    c_blanket = _consent_for(plan, scope="standing_blanket")
    r_blk = pbc.evaluate_plan_consent(run_id="r-blk", surface="approval_store", plan=plan, consent=c_blanket, as_of_utc=AS_OF)
    assert r_blk["verdict"] == "blocked_refused"
    assert "blanket_standing_consent_refused" in r_blk["refusals"]

    # 7. Self-approval refused!
    c_self = _consent_for(plan, approver="planner-bot-1")
    r_self = pbc.evaluate_plan_consent(run_id="r-self", surface="approval_store", plan=plan, consent=c_self, as_of_utc=AS_OF)
    assert r_self["verdict"] == "blocked_refused"
    assert "self_approval_refused" in r_self["refusals"]

    # 8. Multiple internal disks refused & USB target refused!
    t_b = _disk_b()
    multi_plan = pbc.build_plan(
        plan_id="p-multi",
        requester_label="req-1",
        created_at_utc=T_CREATED,
        expires_at_utc=T_EXPIRES,
        targets=[t_a, t_b],
        actions=[
            pbc.build_action(action_id="a1", order=0, operation="wipe", action_class="irreversible", target=t_a, description="Wipe A"),
            pbc.build_action(action_id="a2", order=1, operation="wipe", action_class="irreversible", target=t_b, description="Wipe B"),
        ],
    )
    r_mul = pbc.evaluate_plan_consent(run_id="r-mul", surface="preflight_plan", plan=multi_plan, consent=_consent_for(multi_plan), as_of_utc=AS_OF)
    assert r_mul["verdict"] == "blocked_refused"
    assert "multiple_internal_targets_refused" in r_mul["refusals"]

    t_usb = _disk_a(transport="usb")
    usb_plan = _irrev_plan(t_usb)
    r_usb = pbc.evaluate_plan_consent(run_id="r-usb", surface="preflight_plan", plan=usb_plan, consent=_consent_for(usb_plan), as_of_utc=AS_OF)
    assert r_usb["verdict"] == "blocked_refused"
    assert "usb_target_refused" in r_usb["refusals"]

    # 9. Consent for empty plan used for non-empty request -> refused!
    emp_plan = pbc.build_plan(plan_id="p-emp", requester_label="req-1", created_at_utc=T_CREATED, expires_at_utc=T_EXPIRES, targets=[], actions=[])
    emp_consent = _consent_for(emp_plan)
    r_erep = pbc.evaluate_plan_consent(run_id="r-erep", surface="approval_store", plan=emp_plan, consent=emp_consent, requested_actions=[smuggled], as_of_utc=AS_OF)
    assert r_erep["verdict"] == "blocked_refused"
    assert "empty_plan_consent_replayed_on_nonempty" in r_erep["refusals"]

    # 10. Unknown action class stays unknown (never reversible-by-default)!
    unk_act = pbc.build_action(action_id="a-unk", order=0, operation="mystery_op", action_class="maybe_safe", target=t_a, description="Unknown class")
    assert unk_act["action_class"] == "unknown"
    unk_plan = pbc.build_plan(plan_id="p-unk", requester_label="req-1", created_at_utc=T_CREATED, expires_at_utc=T_EXPIRES, targets=[t_a], actions=[unk_act])
    r_unk = pbc.evaluate_plan_consent(run_id="r-unk", surface="policy_compile", plan=unk_plan, as_of_utc=AS_OF)
    assert r_unk["verdict"] == "blocked_refused"
    assert "unknown_action_class" in r_unk["refusals"]


def test_secret_value_redaction_and_label_override() -> None:
    # Builder refuses secret value shapes outright.
    fake_secret = "sk-" + "A1b2C3d4E5f6G7h8I9j0"
    with pytest.raises(pbc.PlanBoundConsentFailure, match="secret_value_forbidden"):
        pbc.build_copied_item(item_id="ci-bad", what="api_key", source=fake_secret)

    # Raw incoming plan carrying a secret value key OR secret-shaped source is redacted by shape & blocked!
    t = _disk_a()
    raw_plan = {
        "schema": pbc.PLAN_SCHEMA,
        "plan_id": "plan-secret",
        "requester_label": "req-1",
        "created_at_utc": T_CREATED,
        "expires_at_utc": T_EXPIRES,
        "declared_label": "approved",
        "targets": [t],
        "actions": [pbc.build_action(action_id="a1", order=0, operation="copy_key", action_class="reversible", target=t, description="Copy key")],
        "copied_items": [
            {"schema": pbc.COPIED_ITEM_SCHEMA, "item_id": "ci-s", "what": "api_key", "source": fake_secret, "value": "password=SuperSecretValue123"}
        ],
    }
    raw_plan["plan_digest"] = pbc.compute_plan_digest(raw_plan)
    r = pbc.evaluate_plan_consent(run_id="r-sec", surface="approval_store", plan=raw_plan, as_of_utc=AS_OF)
    assert r["verdict"] == "blocked_refused"
    assert r["secret_value_detected"] is True
    assert "secret_value_in_record" in r["refusals"]
    assert r["label_contradicts_shape"] is True
    assert "favourable_label_approved_contradicts_blocked_refused" in r["contradictions"]
    serialized = pbc.canonical_json(r)
    assert fake_secret not in serialized
    assert "SuperSecretValue123" not in serialized
    assert pbc.REDACTED_PLACEHOLDER in serialized


def test_missing_empty_null_type_coercion_scope_and_policy_floors() -> None:
    # Missing/empty/null inputs -> unknown_incomplete (never fabricated pass).
    r_empty = pbc.evaluate_plan_consent()
    assert r_empty["verdict"] == "unknown_incomplete"
    assert r_empty["proceed_allowed"] is False
    assert r_empty["absence_claimable"] is False

    # Stale plan -> unknown_incomplete (not approved/no_consent_needed).
    t = _disk_a()
    stale_plan = pbc.build_plan(plan_id="p-stale", requester_label="req-1", created_at_utc=T_STALE, expires_at_utc=T_EXPIRES, targets=[t], actions=[])
    r_st = pbc.evaluate_plan_consent(run_id="r-st", surface="policy_compile", plan=stale_plan, as_of_utc=AS_OF)
    assert r_st["verdict"] == "blocked_refused"
    assert "stale_record" in r_st["refusals"]

    # Strict JSON rejects duplicate keys & NaN/Infinity.
    with pytest.raises(pbc.PlanBoundConsentFailure, match="duplicate_json_key"):
        pbc.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(pbc.PlanBoundConsentFailure, match="non_finite_json"):
        pbc.strict_loads('{"x": NaN}')

    # Type coercion traps.
    for bad_sz in (True, False, "100", -1, 1.5, 10**400):
        with pytest.raises(pbc.PlanBoundConsentFailure):
            pbc.build_target_identity(label="D", kind="disk", size_bytes=bad_sz)  # type: ignore[arg-type]
    with pytest.raises(pbc.PlanBoundConsentFailure):
        pbc.build_target_identity(label=123, kind="disk")  # type: ignore[arg-type]
    with pytest.raises(pbc.PlanBoundConsentFailure):
        pbc.parse_iso_utc(12345, "ts")

    # Policy floors & unknown keys & bounds.
    for flag in pbc.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(pbc.PlanBoundConsentFailure, match="policy_floor_violation"):
            pbc.validate_policy({flag: True})
        with pytest.raises(pbc.PlanBoundConsentFailure, match="null_policy_field"):
            pbc.validate_policy({flag: None})
        with pytest.raises(pbc.PlanBoundConsentFailure, match="type_error"):
            pbc.validate_policy({flag: "false"})
    with pytest.raises(pbc.PlanBoundConsentFailure, match="unknown_key"):
        pbc.validate_policy({"bypass_consent": True})
    for bad_b in (True, False, 0, -5, 1.5, "60", 10**400, None):
        with pytest.raises(pbc.PlanBoundConsentFailure):
            pbc.validate_policy({"max_consent_ttl_seconds": bad_b})
    assert pbc.validate_policy(None) == pbc.DEFAULT_POLICY

    # Concatenated & synonym scope escapes blocked; non-whole controls pass.
    ok_plan = pbc.build_plan(plan_id="p-sc", requester_label="req-1", created_at_utc=T_CREATED, expires_at_utc=T_EXPIRES, targets=[], actions=[])
    for sc in (
        "fleetwhole",
        "datasetwhole",
        "entirety",
        "wholeness",
        "entire_dataset",
        "Full Dataset",
        "entiretyoffleet",
        "wholeoffleet",
        "systemwide",
        "worldwide",
        "orgwide",
        "companywide",
        "comprehensive",
        "exhaustive",
        "overall",
        "grandtotal",
        "infull",
    ):
        r_sc = pbc.evaluate_plan_consent(run_id="r-sc", surface="preflight_plan", plan=ok_plan, as_of_utc=AS_OF, declared_scope=sc)
        assert r_sc["verdict"] == "blocked_refused", f"scope={sc!r}"
        assert r_sc["fleet_wide_verified"] is False
        assert "subset_presented_as_fleet_whole" in r_sc["contradictions"]
    for benign_sc in ("totality", "subtotal", "fulfillment", "subset_sample"):
        r_ok = pbc.evaluate_plan_consent(run_id="r-ok-sc", surface="preflight_plan", plan=ok_plan, as_of_utc=AS_OF, declared_scope=benign_sc)
        assert r_ok["verdict"] == "no_consent_needed"


def test_duplicate_actions_forgery_replay_and_card_parity() -> None:
    t = _disk_a()
    a1 = pbc.build_action(action_id="a1", order=0, operation="wipe", action_class="irreversible", target=t, description="Wipe")
    # Identical duplicate action tracked without inflating distinct count, refused.
    dup_plan = pbc.build_plan(plan_id="p-dup", requester_label="req-1", created_at_utc=T_CREATED, expires_at_utc=T_EXPIRES, targets=[t], actions=[a1, copy.deepcopy(a1)])
    r_dup = pbc.evaluate_plan_consent(run_id="r-dup", surface="approval_store", plan=dup_plan, consent=_consent_for(dup_plan), as_of_utc=AS_OF)
    assert r_dup["verdict"] == "blocked_refused"
    assert r_dup["denominator"]["distinct_plan_action_count"] == 1
    assert r_dup["denominator"]["duplicate_plan_action_count"] == 1
    assert r_dup["denominator"]["total_plan_action_count"] == 2
    assert "duplicate_action_in_plan" in r_dup["refusals"]

    # Conflicting duplicate action raises outright.
    a1_bad = pbc.build_action(action_id="a1", order=0, operation="other_op", action_class="irreversible", target=t, description="Conflict")
    cdup_plan = pbc.build_plan(plan_id="p-cdup", requester_label="req-1", created_at_utc=T_CREATED, expires_at_utc=T_EXPIRES, targets=[t], actions=[a1, a1_bad])
    with pytest.raises(pbc.PlanBoundConsentFailure, match="duplicate_action_conflict"):
        pbc.evaluate_plan_consent(run_id="r-cdup", surface="approval_store", plan=cdup_plan, as_of_utc=AS_OF)

    # Post-seal edits, missing seal (never raw KeyError), cross-surface replay, and re-sealed verdict flips.
    plan = _irrev_plan(t)
    consent = _consent_for(plan)
    r_ok = pbc.evaluate_plan_consent(run_id="r-base", surface="approval_store", plan=plan, consent=consent, as_of_utc=AS_OF)
    with pytest.raises(pbc.PlanBoundConsentFailure, match="missing_report_fields"):
        pbc.export_plan_consent_kg_triples({"run_id": "missing"})
    with pytest.raises(pbc.PlanBoundConsentFailure, match="replay_mismatch"):
        pbc.verify_plan_consent(r_ok, surface="preflight_plan")
    edited = copy.deepcopy(r_ok)
    edited["proceed_allowed"] = False
    with pytest.raises(pbc.PlanBoundConsentFailure, match="forged_evaluation_seal"):
        pbc.verify_plan_consent(edited)

    for mut in (
        lambda r: r.update({"absence_claimable": True}),
        lambda r: r.update({"fleet_wide_verified": True}),
        lambda r: r.update({"plan_parsed_never_executed": False}),
        lambda r: r.update({"policy": None}),
        lambda r: r.update({"extra_smuggled": 1}),
        lambda r: r.update({"as_of_utc": FUTURE_AS_OF}),
        lambda r: r["denominator"].update({"dropped_action_count": 1}),
        lambda r: r["denominator"].update({"irreversible_action_count": 0}),
    ):
        forged = copy.deepcopy(r_ok)
        mut(forged)
        forged["evaluation_seal"] = pbc.compute_evaluation_seal(forged)
        for fn in (
            pbc.verify_plan_consent,
            pbc.export_plan_consent_kg_triples,
            pbc.project_to_approval_store,
            pbc.project_to_preflight_plan,
            pbc.project_to_policy_compile,
        ):
            with pytest.raises(pbc.PlanBoundConsentFailure):
                fn(forged)

    # Consistent re-seal flipping blocked_refused -> approved_bound rejected by source re-derivation!
    r_blk = pbc.evaluate_plan_consent(run_id="r-blk2", surface="approval_store", plan=plan, consent=_consent_for(plan, scope="standing_blanket"), as_of_utc=AS_OF)
    forged_flip = copy.deepcopy(r_blk)
    forged_flip.update({"verdict": "approved_bound", "proceed_allowed": True, "claim_blocked": False, "refusals": [], "consent_scope": "single_plan"})
    forged_flip["evaluation_seal"] = pbc.compute_evaluation_seal(forged_flip)
    with pytest.raises(pbc.PlanBoundConsentFailure, match="rederivation_mismatch"):
        pbc.verify_plan_consent(
            forged_flip,
            run_id="r-blk2",
            surface="approval_store",
            plan=plan,
            consent=_consent_for(plan, scope="standing_blanket"),
            as_of_utc=AS_OF,
        )

    # No-source verify reports unverifiable_no_source_records, projections mark seal-only.
    assert pbc.verify_plan_consent(r_ok)["verification_mode"] == "unverifiable_no_source_records"
    assert pbc.project_to_approval_store(r_ok)["export_verification"] == "seal_and_shape_only_not_source_rederived"

    # CARD parity across both copies.
    c1 = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    c2 = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert c1 == c2
    for marker in (
        "_compose.plan_bound_consent",
        "approved_bound",
        "blocked_refused",
        "unknown_incomplete",
        "no_consent_needed",
        "live_disk_partitioner",
        "live_credential_keychain",
        "live_cloud_iam_mutator",
        "live_os_installer",
    ):
        assert marker in c1


def test_t3os1_residuals_operation_shape_temporal_order_external_transport_and_nosource_relabel() -> None:
    t = _disk_a()

    # 1. Destructive operation verbs smuggled under action_class="reversible" NEVER read no_consent_needed!
    for op in (
        "wipe_disk",
        "format_disk",
        "delete_all",
        "partition_disk",
        "factory_reset",
        "factoryreset",
        "FactoryReset",
        "provision",
        "bootstrap",
        "deploy",
        "upgradeos",
        "upgrade_os",
        "ddwrite",
    ):
        smug = pbc.build_action(
            action_id="a-smug",
            order=0,
            operation=op,
            action_class="reversible",
            target=t,
            description="Routine maintenance",
        )
        p = pbc.build_plan(
            plan_id="p-smug-op",
            requester_label="req-1",
            created_at_utc=T_CREATED,
            expires_at_utc=T_EXPIRES,
            targets=[t],
            actions=[smug],
        )
        r = pbc.evaluate_plan_consent(run_id="r-smug-op", surface="approval_store", plan=p, as_of_utc=AS_OF)
        assert r["verdict"] == "blocked_refused", f"op={op!r}"
        assert r["proceed_allowed"] is False
        assert r["consent_required"] is True
        assert "action_class_contradicts_shape" in r["refusals"]
        assert "action_class_reversible_contradicts_shape_irreversible:a-smug" in r["contradictions"]

    # 2. Benign operation name with destructive description smuggled as reversible is ALSO elevated & blocked!
    desc_smug = pbc.build_action(
        action_id="a-desc",
        order=0,
        operation="read_info",
        action_class="reversible",
        target=t,
        description="Wipe and format the disk irreversibly",
    )
    p_desc = pbc.build_plan(
        plan_id="p-desc",
        requester_label="req-1",
        created_at_utc=T_CREATED,
        expires_at_utc=T_EXPIRES,
        targets=[t],
        actions=[desc_smug],
    )
    r_desc = pbc.evaluate_plan_consent(run_id="r-desc", surface="preflight_plan", plan=p_desc, as_of_utc=AS_OF)
    assert r_desc["verdict"] == "blocked_refused"
    assert r_desc["proceed_allowed"] is False
    assert "action_class_contradicts_shape" in r_desc["refusals"]

    # Benign reversible/read controls still pass!
    for benign_op, benign_desc in (("read_disk_info", "Read disk geometry only"), ("list_files", "Inspect directory entries")):
        b_act = pbc.build_action(action_id="a-ok", order=0, operation=benign_op, action_class="reversible", target=t, description=benign_desc)
        b_plan = pbc.build_plan(plan_id="p-benign", requester_label="req-1", created_at_utc=T_CREATED, expires_at_utc=T_EXPIRES, targets=[t], actions=[b_act])
        assert pbc.evaluate_plan_consent(run_id="r-benign", surface="policy_compile", plan=b_plan, as_of_utc=AS_OF)["verdict"] == "no_consent_needed"

    # 3. Consent approved BEFORE plan created is refused!
    plan = _irrev_plan(t)
    c_early = pbc.build_consent(
        consent_id="c-early",
        plan=plan,
        approver_label="operator-1",
        approved_at_utc="2026-12-27T10:00:00Z",  # 1 hour before plan.created_at_utc (11:00Z)
        expires_at_utc=T_EXPIRES,
    )
    r_early = pbc.evaluate_plan_consent(run_id="r-early", surface="approval_store", plan=plan, consent=c_early, as_of_utc=AS_OF)
    assert r_early["verdict"] == "blocked_refused"
    assert "consent_before_plan_created" in r_early["refusals"]

    # 4. Destructive target on external / thunderbolt transport is refused consistently with usb/removable!
    for ext_tr in ("external", "thunderbolt"):
        t_ext = _disk_a(transport=ext_tr)
        p_ext = _irrev_plan(t_ext)
        r_ext = pbc.evaluate_plan_consent(run_id="r-ext", surface="preflight_plan", plan=p_ext, consent=_consent_for(p_ext), as_of_utc=AS_OF)
        assert r_ext["verdict"] == "blocked_refused", f"transport={ext_tr!r}"
        assert "external_target_refused" in r_ext["refusals"]

    # 5. No-source projection marks source_binding_verified=False and rejects hidden REDACTED_PLACEHOLDER relabel!
    r_ok = pbc.evaluate_plan_consent(run_id="r-ns", surface="approval_store", plan=plan, consent=_consent_for(plan), as_of_utc=AS_OF)
    assert pbc.project_to_approval_store(r_ok)["source_binding_verified"] is False
    forged_sec = copy.deepcopy(r_ok)
    forged_sec["copied_items_sanitized"][0]["source"] = pbc.REDACTED_PLACEHOLDER
    forged_sec["evaluation_seal"] = pbc.compute_evaluation_seal(forged_sec)
    with pytest.raises(pbc.PlanBoundConsentFailure, match="REDACTED_PLACEHOLDER"):
        pbc.project_to_approval_store(forged_sec)


def test_t3os2_adjacent_concatenated_ops_install_and_scope_synonyms() -> None:
    t = _disk_a()

    # Concatenated destructive operations & "install" / "install_os" / "installos" labelled reversible MUST elevate & block!
    for op in ("wipedisk", "wipeDisk", "formatdrive", "install", "install_os", "installos", "reinstall", "reimage"):
        smug = pbc.build_action(
            action_id="a-adj",
            order=0,
            operation=op,
            action_class="reversible",
            target=t,
            description="Routine operation",
        )
        p = pbc.build_plan(
            plan_id="p-adj",
            requester_label="req-1",
            created_at_utc=T_CREATED,
            expires_at_utc=T_EXPIRES,
            targets=[t],
            actions=[smug],
        )
        r = pbc.evaluate_plan_consent(run_id="r-adj", surface="approval_store", plan=p, as_of_utc=AS_OF)
        assert r["verdict"] == "blocked_refused", f"op={op!r}"
        assert r["proceed_allowed"] is False
        assert r["consent_required"] is True
        assert "action_class_contradicts_shape" in r["refusals"]

    # Concatenated benign controls stay reversible.
    for benign_op in ("readdiskinfo", "listfiles", "inspectstate"):
        b = pbc.build_action(action_id="a-ok", order=0, operation=benign_op, action_class="reversible", target=t, description="Read only")
        pb = pbc.build_plan(plan_id="p-b", requester_label="req-1", created_at_utc=T_CREATED, expires_at_utc=T_EXPIRES, targets=[t], actions=[b])
        assert pbc.evaluate_plan_consent(run_id="r-b", surface="policy_compile", plan=pb, as_of_utc=AS_OF)["verdict"] == "no_consent_needed"

    # Scope planetwide / allinclusive blocked on subset; controls stay unblocked.
    ok_plan = pbc.build_plan(plan_id="p-sc2", requester_label="req-1", created_at_utc=T_CREATED, expires_at_utc=T_EXPIRES, targets=[], actions=[])
    for sc in ("planetwide", "planet-wide", "allinclusive", "all-inclusive", "all_inclusive", "enterprisewide", "clusterwide"):
        r_sc = pbc.evaluate_plan_consent(run_id="r-sc2", surface="preflight_plan", plan=ok_plan, as_of_utc=AS_OF, declared_scope=sc)
        assert r_sc["verdict"] == "blocked_refused", f"scope={sc!r}"
        assert r_sc["fleet_wide_verified"] is False
        assert "subset_presented_as_fleet_whole" in r_sc["contradictions"]
    for benign_sc in ("totality", "subtotal", "subset_sample", "inclusive_bounds"):
        assert pbc.evaluate_plan_consent(run_id="r-ok-sc2", surface="preflight_plan", plan=ok_plan, as_of_utc=AS_OF, declared_scope=benign_sc)["verdict"] == "no_consent_needed"
