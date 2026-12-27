"""Core unit tests & full negative-test matrix for t3os #2 credential blast-radius and revocation ledger."""

from __future__ import annotations

import copy
from pathlib import Path
import random
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import credential_blast_radius as cbr  # noqa: E402

AS_OF = "2026-12-27T12:00:00Z"
T_CREATED = "2026-12-27T10:00:00Z"
T_EXP_OK = "2027-01-10T12:00:00Z"
T_EXP_PAST = "2026-12-26T12:00:00Z"
T_STALE = "2026-12-18T00:00:00Z"
FUTURE_AS_OF = "2099-01-01T00:00:00Z"


def _bounded_cred(cid: str = "cred-a1", label: str = "Cred-Service-A", **extra: object) -> dict:
    kw: dict[str, object] = {
        "cred_id": cid,
        "label": label,
        "kind": "api_token",
        "source_ref": "vault:slot-a",
        "scope_class": "narrow",
        "sharing_mode": "per_agent",
        "shared_with_agents": ["agent-1"],
        "ownership_class": "dedicated",
        "status": "active",
        "created_at_utc": T_CREATED,
        "expires_at_utc": T_EXP_OK,
        "rotated_at_utc": T_CREATED,
        "reachable_surfaces": ["repo_reader"],
        "revocation_step": "Revoke token in console slot-a",
        "revocation_owner": "operator-1",
    }
    kw.update(extra)
    return cbr.build_credential(**kw)  # type: ignore[arg-type]


def test_benign_bounded_shuffled_probe_and_floor_boundaries() -> None:
    c1 = _bounded_cred("cred-a1", "Cred-Service-A")
    c2 = _bounded_cred("cred-a2", "Cred-Service-B")
    r = cbr.evaluate_credential_blast_radius(
        run_id="r-ok",
        surface="confinement",
        env_id="env-case-a",
        credentials=[c1, c2],
        as_of_utc=AS_OF,
        policy=None,
    )
    assert r["verdict"] == "bounded_revocable"
    assert r["claim_blocked"] is False
    assert r["blast_radius_elevated"] is False
    assert r["revocation_ready"] is True
    assert r["absence_claimable"] is False
    assert r["fleet_wide_verified"] is False
    assert r["denominator"]["loss_checklist_count"] == 2
    assert r["denominator"]["distinct_credential_count"] == 2
    assert r["denominator"]["dropped_credential_count"] == 0
    assert r["injection_consequence"]["absence_claimable"] is False

    # Shuffled input produces bit-for-bit identical report & seal!
    shuf = [c1, c2]
    random.Random(11).shuffle(shuf)
    r_shuf = cbr.evaluate_credential_blast_radius(
        run_id="r-ok",
        surface="confinement",
        env_id="env-case-a",
        credentials=shuf,
        as_of_utc=AS_OF,
    )
    assert r_shuf == r
    assert r_shuf["evaluation_seal"] == r["evaluation_seal"]

    # Source re-derivation passes through KG and all wired projections.
    src = {"run_id": "r-ok", "surface": "confinement", "env_id": "env-case-a", "credentials": [c1, c2], "as_of_utc": AS_OF}
    assert cbr.verify_credential_blast_radius(r, **src)["verification_mode"] == "source_rederived"
    kg = cbr.export_credential_blast_radius_kg_triples(r, verify_source=src)
    assert kg["export_verification"] == "source_rederived"
    assert kg["absence_claimable"] is False
    for fn in (cbr.project_to_confinement, cbr.project_to_injection_shield, cbr.project_to_policy_compile):
        p = fn(r, verify_source=src)
        assert p["export_verification"] == "source_rederived"
        assert p["source_binding_verified"] is True
        assert p["absence_claimable"] is False

    # Empty inventory without probe -> unknown_empty_inventory; with valid sealed probe -> empty_probed_claim (absence_claimable STILL false!).
    assert cbr.evaluate_credential_blast_radius(run_id="r-e1", surface="confinement", env_id="env-e", credentials=[], as_of_utc=AS_OF)["verdict"] == "unknown_empty_inventory"
    probe = cbr.build_absence_probe(probe_id="pr-1", env_id="env-e", probe_mode="offline_fixture", probed_at_utc=T_CREATED, item_count_observed=0)
    r_pr = cbr.evaluate_credential_blast_radius(run_id="r-e2", surface="confinement", env_id="env-e", credentials=[], absence_probe=probe, as_of_utc=AS_OF)
    assert r_pr["verdict"] == "empty_probed_claim"
    assert r_pr["absence_claimable"] is False
    assert r_pr["claim_blocked"] is True

    # Boundary values at policy floors accepted.
    fpol = cbr.validate_policy({"max_credentials": 1, "max_agents_per_cred": 1, "max_surfaces_per_cred": 1, "max_record_age_seconds": 60, "expiring_soon_window_seconds": 60})
    fc = cbr.build_credential(
        cred_id="c-fl",
        label="Cred-Floor",
        kind="api_token",
        source_ref="vault:f",
        scope_class="narrow",
        sharing_mode="per_agent",
        shared_with_agents=["a1"],
        ownership_class="dedicated",
        status="active",
        created_at_utc="2026-12-27T11:59:00Z",
        expires_at_utc=T_EXP_OK,
        reachable_surfaces=["s1"],
        revocation_step="Revoke in console",
        revocation_owner="op-1",
    )
    assert cbr.evaluate_credential_blast_radius(run_id="r-fl", surface="policy_compile", env_id="env-f", credentials=[fc], as_of_utc=AS_OF, policy=fpol)["verdict"] == "bounded_revocable"


def test_tailored_abuse_personal_shared_expired_missing_rev_unknown_scope_and_sudo() -> None:
    # 1. Personal credential labelled "dedicated" + env labelled "sandboxed" -> shape governs, contradictions named!
    c_pers = _bounded_cred("c-pers", "Personal-Gmail-Token", kind="personal_email", ownership_class="dedicated")
    r_pers = cbr.evaluate_credential_blast_radius(
        run_id="r-pers",
        surface="injection_shield",
        env_id="env-1",
        credentials=[c_pers],
        as_of_utc=AS_OF,
        declared_label="sandboxed",
    )
    assert r_pers["verdict"] == "elevated_blast_radius"
    assert r_pers["blast_radius_elevated"] is True
    assert "ownership_dedicated_contradicts_personal_shape:c-pers" in r_pers["contradictions"]
    assert "favourable_label_sandboxed_contradicts_elevated_blast_radius" in r_pers["contradictions"]

    # 2. Shared token labelled "per_agent" with 2 agents -> shape governs!
    c_sh = _bounded_cred("c-sh", "Shared-Service-Token", sharing_mode="per_agent", shared_with_agents=["agent-1", "agent-2"])
    r_sh = cbr.evaluate_credential_blast_radius(run_id="r-sh", surface="confinement", env_id="env-1", credentials=[c_sh], as_of_utc=AS_OF, declared_label="isolated")
    assert r_sh["verdict"] == "elevated_blast_radius"
    assert "sharing_per_agent_contradicts_multi_agent:c-sh" in r_sh["contradictions"]
    assert "favourable_label_isolated_contradicts_elevated_blast_radius" in r_sh["contradictions"]

    # 3. Missing revocation step -> incomplete_revocation, never assumed revocable!
    c_norev = _bounded_cred("c-nr", "No-Rev-Token", revocation_step=None)
    r_nr = cbr.evaluate_credential_blast_radius(run_id="r-nr", surface="policy_compile", env_id="env-1", credentials=[c_norev], as_of_utc=AS_OF)
    assert r_nr["verdict"] == "incomplete_revocation"
    assert r_nr["revocation_ready"] is False
    assert r_nr["loss_checklist"][0]["status"] == "missing_revocation_step"

    # 4. Expired credential still listed active -> elevated_blast_radius + contradiction!
    c_exp = _bounded_cred("c-exp", "Old-Token", status="active", expires_at_utc=T_EXP_PAST)
    r_exp = cbr.evaluate_credential_blast_radius(run_id="r-exp", surface="confinement", env_id="env-1", credentials=[c_exp], as_of_utc=AS_OF)
    assert r_exp["verdict"] == "elevated_blast_radius"
    assert "expired_credential_listed_active:c-exp" in r_exp["contradictions"]

    # 5. Unknown scope stays unknown (never narrow-by-default)!
    c_unk = _bounded_cred("c-unk", "Mystery-Token", scope_class="probably_fine")
    assert c_unk["scope_class"] == "unknown"
    r_unk = cbr.evaluate_credential_blast_radius(run_id="r-unk", surface="policy_compile", env_id="env-1", credentials=[c_unk], as_of_utc=AS_OF)
    assert r_unk["verdict"] == "incomplete_revocation"
    assert r_unk["denominator"]["unknown_attribute_credential_count"] == 1

    # 6. Passwordless-sudo / shared-user posture explicitly rejected!
    r_sudo = cbr.evaluate_credential_blast_radius(
        run_id="r-sudo",
        surface="confinement",
        env_id="env-sudo",
        env_posture="shared_user_passwordless_sudo",
        credentials=[_bounded_cred()],
        as_of_utc=AS_OF,
    )
    assert r_sudo["verdict"] == "blocked_secret_leak"
    assert r_sudo["passwordless_sudo_rejected"] is True
    assert "passwordless_sudo_posture_rejected" in r_sudo["contradictions"]


def test_secret_value_planted_missing_null_types_scope_and_policy_floors() -> None:
    fake_secret = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
    with pytest.raises(cbr.CredentialBlastRadiusFailure, match="secret_value_forbidden"):
        cbr.build_credential(
            cred_id="c-bad",
            label="Token",
            kind="api_token",
            source_ref=fake_secret,
            created_at_utc=T_CREATED,
        )

    raw_c = _bounded_cred("c-raw", "Raw-Cred")
    raw_c["source_ref"] = fake_secret
    raw_c["value"] = "password=HiddenSecretValue99"
    raw_c["cred_seal"] = cbr.compute_credential_seal(raw_c)
    r_sec = cbr.evaluate_credential_blast_radius(run_id="r-sec", surface="injection_shield", env_id="env-1", credentials=[raw_c], as_of_utc=AS_OF)
    assert r_sec["verdict"] == "blocked_secret_leak"
    assert r_sec["secret_value_detected"] is True
    ser = cbr.canonical_json(r_sec)
    assert fake_secret not in ser
    assert "HiddenSecretValue99" not in ser
    assert cbr.REDACTED_PLACEHOLDER in ser

    # Missing/empty/null inputs -> unknown_empty_inventory (never fabricated pass).
    r_emp = cbr.evaluate_credential_blast_radius()
    assert r_emp["verdict"] == "unknown_empty_inventory"
    assert r_emp["absence_claimable"] is False

    # Stale record -> incomplete_revocation.
    c_st = _bounded_cred("c-st", "Stale-Cred", created_at_utc=T_STALE)
    assert cbr.evaluate_credential_blast_radius(run_id="r-st", surface="confinement", env_id="env-1", credentials=[c_st], as_of_utc=AS_OF)["verdict"] == "incomplete_revocation"

    # Strict JSON & type coercion traps.
    with pytest.raises(cbr.CredentialBlastRadiusFailure, match="duplicate_json_key"):
        cbr.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(cbr.CredentialBlastRadiusFailure, match="non_finite_json"):
        cbr.strict_loads('{"x": NaN}')
    for bad_b in (True, False, 0, -1, 1.5, "60", 10**400, None):
        with pytest.raises(cbr.CredentialBlastRadiusFailure):
            cbr.validate_policy({"max_credentials": bad_b})
    with pytest.raises(cbr.CredentialBlastRadiusFailure, match="invalid_timestamp"):
        cbr.parse_iso_utc(12345, "ts")

    # Policy floors & unknown keys.
    for flag in cbr.POLICY_FLOOR_FLAG_KEYS:
        with pytest.raises(cbr.CredentialBlastRadiusFailure, match="policy_floor_violation"):
            cbr.validate_policy({flag: True})
        with pytest.raises(cbr.CredentialBlastRadiusFailure, match="null_policy_field"):
            cbr.validate_policy({flag: None})
        with pytest.raises(cbr.CredentialBlastRadiusFailure, match="type_error"):
            cbr.validate_policy({flag: "false"})
    with pytest.raises(cbr.CredentialBlastRadiusFailure, match="unknown_key"):
        cbr.validate_policy({"ignore_personal_credentials": True})
    assert cbr.validate_policy(None) == cbr.DEFAULT_POLICY

    # Scope synonyms blocked; non-whole controls pass.
    c_ok = _bounded_cred()
    for sc in ("fleetwhole", "datasetwhole", "entiretyoffleet", "systemwide", "comprehensive", "grandtotal", "infull"):
        r_sc = cbr.evaluate_credential_blast_radius(run_id="r-sc", surface="confinement", env_id="env-1", credentials=[c_ok], as_of_utc=AS_OF, declared_scope=sc)
        assert r_sc["verdict"] == "blocked_secret_leak", f"scope={sc!r}"
        assert r_sc["fleet_wide_verified"] is False
        assert "subset_presented_as_fleet_whole" in r_sc["contradictions"]
    for benign_sc in ("totality", "subtotal", "fulfillment", "subset_sample"):
        assert cbr.evaluate_credential_blast_radius(run_id="r-ok-sc", surface="confinement", env_id="env-1", credentials=[c_ok], as_of_utc=AS_OF, declared_scope=benign_sc)["verdict"] == "bounded_revocable"


def test_duplicates_forgery_replay_and_card_parity() -> None:
    c1 = _bounded_cred("c1", "Cred-1")
    r_dup = cbr.evaluate_credential_blast_radius(run_id="r-dup", surface="confinement", env_id="env-1", credentials=[c1, copy.deepcopy(c1)], as_of_utc=AS_OF)
    assert r_dup["verdict"] == "incomplete_revocation"
    assert r_dup["denominator"]["distinct_credential_count"] == 1
    assert r_dup["denominator"]["duplicate_credential_count"] == 1
    assert r_dup["denominator"]["total_input_credential_count"] == 2

    c1_bad = _bounded_cred("c1", "Different-Cred")
    with pytest.raises(cbr.CredentialBlastRadiusFailure, match="duplicate_cred_conflict"):
        cbr.evaluate_credential_blast_radius(run_id="r-cdup", surface="confinement", env_id="env-1", credentials=[c1, c1_bad], as_of_utc=AS_OF)

    # Missing seal (never raw KeyError), cross-surface replay, post-seal edit, re-sealed flips.
    r_ok = cbr.evaluate_credential_blast_radius(run_id="r-base", surface="confinement", env_id="env-1", credentials=[c1], as_of_utc=AS_OF)
    with pytest.raises(cbr.CredentialBlastRadiusFailure, match="missing_report_fields"):
        cbr.export_credential_blast_radius_kg_triples({"run_id": "missing"})
    with pytest.raises(cbr.CredentialBlastRadiusFailure, match="replay_mismatch"):
        cbr.verify_credential_blast_radius(r_ok, surface="injection_shield")
    edited = copy.deepcopy(r_ok)
    edited["revocation_ready"] = False
    with pytest.raises(cbr.CredentialBlastRadiusFailure, match="forged_evaluation_seal"):
        cbr.verify_credential_blast_radius(edited)

    for mut in (
        lambda r: r.update({"absence_claimable": True}),
        lambda r: r.update({"fleet_wide_verified": True}),
        lambda r: r.update({"policy": None}),
        lambda r: r.update({"extra_smuggled": 1}),
        lambda r: r.update({"as_of_utc": FUTURE_AS_OF}),
        lambda r: r["denominator"].update({"dropped_credential_count": 1}),
        lambda r: r["denominator"].update({"loss_checklist_count": 0}),
        lambda r: r["injection_consequence"].update({"absence_claimable": True}),
    ):
        forged = copy.deepcopy(r_ok)
        mut(forged)
        forged["evaluation_seal"] = cbr.compute_evaluation_seal(forged)
        for fn in (
            cbr.verify_credential_blast_radius,
            cbr.export_credential_blast_radius_kg_triples,
            cbr.project_to_confinement,
            cbr.project_to_injection_shield,
            cbr.project_to_policy_compile,
        ):
            with pytest.raises(cbr.CredentialBlastRadiusFailure):
                fn(forged)

    # Consistent re-seal flipping elevated_blast_radius -> bounded_revocable rejected by source re-derivation!
    c_pers = _bounded_cred("c-p", "Personal-Gmail", kind="personal_email", ownership_class="personal")
    r_el = cbr.evaluate_credential_blast_radius(run_id="r-el", surface="confinement", env_id="env-1", credentials=[c_pers], as_of_utc=AS_OF)
    forged_flip = copy.deepcopy(r_el)
    forged_flip.update({"verdict": "bounded_revocable", "claim_blocked": False, "blast_radius_elevated": False, "contradictions": [], "label_contradicts_shape": False})
    forged_flip["credential_audits"][0]["effective_ownership_class"] = "dedicated"
    forged_flip["denominator"]["personal_credential_count"] = 0
    forged_flip["evaluation_seal"] = cbr.compute_evaluation_seal(forged_flip)
    with pytest.raises(cbr.CredentialBlastRadiusFailure, match="rederivation_mismatch"):
        cbr.verify_credential_blast_radius(forged_flip, run_id="r-el", surface="confinement", env_id="env-1", credentials=[c_pers], as_of_utc=AS_OF)

    # CARD parity across both copies.
    ca = (_REPO_ROOT / "harness-runtime-governor" / "CARD.md").read_text(encoding="utf-8")
    cb = (_REPO_ROOT / "cards" / "harness-runtime-governor.md").read_text(encoding="utf-8")
    assert ca == cb
    for marker in (
        "_compose.credential_blast_radius",
        "bounded_revocable",
        "elevated_blast_radius",
        "incomplete_revocation",
        "live_keychain_reader",
        "live_oauth_token_revoker",
        "live_cloud_iam_scanner",
        "live_password_manager_bridge",
    ):
        assert marker in ca


def test_t3os2_residuals_reachable_surface_shape_minors_and_nosource_label() -> None:
    # 1. Narrow/dedicated/per-agent credential reaching high-risk surfaces (incl. separator/case/camelCase/concatenated) MUST elevate & contradict!
    for surf in (
        "prod_admin",
        "Prod-Admin",
        "prodAdmin",
        "prodadmin",
        "root_shell",
        "rootshell",
        "iam_admin",
        "iamadmin",
        "deploy_prod",
        "deployprod",
        "account_recovery",
        "accountrecovery",
        "billing",
        "billing_portal",
        "adminConsole",
        "owner",
        "gcp_owner",
        "gcpowner",
        "secrets_vault",
        "secretsvault",
        "password_reset",
        "passwordreset",
        "mfa_reset",
        "mfareset",
        "treasury",
        "finance",
        "master_key",
        "masterkey",
        "account_takeover",
        "accounttakeover",
        "takeover",
    ):
        c_hr = _bounded_cred("c-hr", "Narrow-Labelled-Cred", scope_class="narrow", reachable_surfaces=[surf])
        r_hr = cbr.evaluate_credential_blast_radius(
            run_id="r-hr",
            surface="confinement",
            env_id="env-1",
            credentials=[c_hr],
            as_of_utc=AS_OF,
            declared_label="sandboxed",
        )
        assert r_hr["verdict"] == "elevated_blast_radius", f"surf={surf!r}"
        assert r_hr["blast_radius_elevated"] is True
        assert r_hr["claim_blocked"] is True
        assert r_hr["credential_audits"][0]["effective_scope_class"] == "high"
        assert "high_risk_reachable_surface" in r_hr["credential_audits"][0]["blast_flags"]
        assert "scope_narrow_contradicts_high_risk_surface:c-hr" in r_hr["contradictions"]
        assert "favourable_label_sandboxed_contradicts_elevated_blast_radius" in r_hr["contradictions"]

    # Benign narrow surfaces must NOT false-positive.
    for benign_surf in ("read_docs", "ci_status", "repo_reader", "product_catalog", "reproduce_bug", "subtotal_service", "totality_check", "key_status"):
        c_ok = _bounded_cred("c-ok", "Narrow-Cred", scope_class="narrow", reachable_surfaces=[benign_surf])
        r_ok = cbr.evaluate_credential_blast_radius(
            run_id="r-ok-surf",
            surface="confinement",
            env_id="env-1",
            credentials=[c_ok],
            as_of_utc=AS_OF,
        )
        assert r_ok["verdict"] == "bounded_revocable", f"benign_surf={benign_surf!r}"

    # 2. Scope synonyms planetwide / allinclusive (and variants) blocked on subset!
    c_base = _bounded_cred()
    for sc in ("planetwide", "planet-wide", "allinclusive", "all-inclusive", "all_inclusive", "enterprisewide", "clusterwide", "networkwide"):
        r_sc = cbr.evaluate_credential_blast_radius(
            run_id="r-sc2",
            surface="policy_compile",
            env_id="env-1",
            credentials=[c_base],
            as_of_utc=AS_OF,
            declared_scope=sc,
        )
        assert r_sc["verdict"] == "blocked_secret_leak", f"scope={sc!r}"
        assert r_sc["fleet_wide_verified"] is False
        assert "subset_presented_as_fleet_whole" in r_sc["contradictions"]

    # 3. Minors tightened: vague revocation step ('x') & self-agent revocation owner -> incomplete_revocation!
    for vague_step in ("x", "n/a", "tbd", "revoke"):
        c_v = _bounded_cred("c-v", "Vague-Rev", revocation_step=vague_step)
        r_v = cbr.evaluate_credential_blast_radius(run_id="r-v", surface="policy_compile", env_id="env-1", credentials=[c_v], as_of_utc=AS_OF)
        assert r_v["verdict"] == "incomplete_revocation", f"step={vague_step!r}"
        assert r_v["revocation_ready"] is False
        assert "vague_revocation_step:c-v" in r_v["contradictions"]

    c_self = _bounded_cred("c-self", "Self-Owned-Rev", shared_with_agents=["agent-1"], revocation_owner="agent-1")
    r_self = cbr.evaluate_credential_blast_radius(run_id="r-self", surface="confinement", env_id="env-1", credentials=[c_self], as_of_utc=AS_OF)
    assert r_self["verdict"] == "incomplete_revocation"
    assert r_self["revocation_ready"] is False
    assert "self_agent_revocation_owner:c-self" in r_self["contradictions"]

    # Future created_at_utc and future rotated_at_utc raise future_timestamp.
    c_fut_cr = _bounded_cred("c-fc", "Fut-Cr", created_at_utc="2026-12-27T13:00:00Z")
    with pytest.raises(cbr.CredentialBlastRadiusFailure, match="future_timestamp"):
        cbr.evaluate_credential_blast_radius(run_id="r-fc", surface="confinement", env_id="env-1", credentials=[c_fut_cr], as_of_utc=AS_OF)
    c_fut_rot = _bounded_cred("c-fr", "Fut-Rot", rotated_at_utc="2026-12-27T13:00:00Z")
    with pytest.raises(cbr.CredentialBlastRadiusFailure, match="future_timestamp"):
        cbr.evaluate_credential_blast_radius(run_id="r-fr", surface="confinement", env_id="env-1", credentials=[c_fut_rot], as_of_utc=AS_OF)

    # Declared minor: no-rotation (rotated_at_utc=None) still reads bounded_revocable & is declared in limitations.
    c_norot = _bounded_cred("c-norot", "No-Rot", rotated_at_utc=None)
    r_norot = cbr.evaluate_credential_blast_radius(run_id="r-nr", surface="confinement", env_id="env-1", credentials=[c_norot], as_of_utc=AS_OF)
    assert r_norot["verdict"] == "bounded_revocable"
    assert any("rotated_at_utc=null" in lim for lim in r_norot["limitations"])

    # Declared minor: no-source projection is explicitly seal-only (never promoted to source_rederived).
    r_ok = cbr.evaluate_credential_blast_radius(run_id="r-ns", surface="confinement", env_id="env-1", credentials=[c_base], as_of_utc=AS_OF)
    for fn in (cbr.project_to_confinement, cbr.project_to_injection_shield, cbr.project_to_policy_compile):
        p = fn(r_ok)
        assert p["export_verification"] == "seal_and_shape_only_not_source_rederived"
        assert p["source_binding_verified"] is False
    assert cbr.verify_credential_blast_radius(r_ok)["verification_mode"] == "unverifiable_no_source_records"
    assert any("seal_and_shape_only_not_source_rederived" in lim for lim in r_ok["limitations"])
    assert any("plain-phrase secrets" in lim for lim in r_ok["limitations"])
