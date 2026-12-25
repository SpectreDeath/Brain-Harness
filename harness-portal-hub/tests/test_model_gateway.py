"""Permanent negative-test matrix for pure-stdlib quota-aware model gateway."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import sys

from click.testing import CliRunner
import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = HARNESS_ROOT.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_DIR = HARNESS_ROOT / ".agents" / "skills" / "agora-mcp-workbench-architect" / "scripts"
GOV_TOOLS_DIR = REPO_ROOT / "harness-runtime-governor" / "_tools"

for p in (TOOLS_DIR, CLI_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import portal_cli  # noqa: E402
from portal_core import (  # noqa: E402
    MODEL_GATEWAY_PORT_SCHEMA,
    MODEL_GATEWAY_REPORT_SCHEMA,
    MODEL_ROUTING_DECISION_SCHEMA,
    TargetFailure,
    adapt_connection,
    compute_decision_seal,
    connections_health,
    evaluate_model_gateway,
    export_kg_triples,
    record_completion_debit,
    run_model_gateway_manifest,
    verify_bundle,
    verify_routing_decision,
)

FIXTURES_DIR = HARNESS_ROOT / "fixtures"
VALID_RECEIPT = "compb:" + "a" * 64


def _base_manifest(**overrides: object) -> dict:
    m: dict = {
        "gateway_id": "test-gw",
        "as_of_utc": "2026-12-25T16:00:00Z",
        "probe_max_age_s": 300,
        "decision_ttl_s": 600,
        "endpoints": [
            {
                "label": "frontier-1",
                "kind": "frontier",
                "transport": "openai_compatible_http",
                "endpoint_url": "https://api.frontier.example/v1",
                "in_place": True,
                "vendored": False,
                "cost_class": "cap_metered",
                "bounds": {"max_tokens": 8192, "max_loops": 1, "context_limit": 128000, "max_cost_pct": 25.0},
                "fallbacks": ["exec-1", "local-1"],
            },
            {
                "label": "exec-1",
                "kind": "executor",
                "transport": "openai_compatible_http",
                "endpoint_url": "https://api.executor.example/v1",
                "in_place": True,
                "vendored": False,
                "cost_class": "cap_metered",
                "bounds": {"max_tokens": 4096, "max_loops": 1, "context_limit": 64000, "max_cost_pct": 10.0},
                "fallbacks": ["local-1"],
            },
            {
                "label": "local-1",
                "kind": "local",
                "transport": "loopback_http",
                "endpoint_url": "http://127.0.0.1:11434/v1",
                "in_place": True,
                "vendored": False,
                "runtime": "llama.cpp",
                "loop_control": "startup_bound",
                "cost_class": "local_free",
                "bounds": {"max_tokens": 4096, "loop_count": 2, "max_loops": 4, "context_limit": 32768},
                "fallbacks": [],
            },
        ],
        "health_probes": {
            "frontier-1": {"status": "healthy", "probed_at_utc": "2026-12-25T15:59:00Z"},
            "exec-1": {"status": "healthy", "probed_at_utc": "2026-12-25T15:59:00Z"},
            "local-1": {"status": "healthy", "probed_at_utc": "2026-12-25T15:59:00Z"},
        },
        "budget_state": {
            "scope_type": "run",
            "scope_id": "run-1",
            "spend_coverage": "complete",
            "cap_pct_limit": 100.0,
            "cap_pct_spent": 10.0,
            "max_tokens": 100000,
            "tokens_spent": 10000,
            "max_loops": 50,
            "loops_spent": 5,
        },
        "requests": [
            {
                "decision_id": "d1",
                "task_class": "plan",
                "target": "Case-MG",
                "requested_tokens": 1024,
                "estimated_cap_pct": 5.0,
                "receipt_digest": VALID_RECEIPT,
            }
        ],
    }
    m.update(overrides)
    return m


# 1. Clean fixture, CLI roundtrip, bundle/KG verification, and live budget ledger binding.
def test_fixture_model_gateway_cli_bundle_kg_and_budget_ledger(tmp_path: Path) -> None:
    report = run_model_gateway_manifest(FIXTURES_DIR / "model_gateway_manifest.json")
    assert report["schema"] == MODEL_GATEWAY_REPORT_SCHEMA
    assert report["live_inference_path"] is False
    assert report["vendored"] is False
    assert report["in_place"] is True
    assert report["absence_claimable"] is False
    assert report["counts"]["endpoint_count"] == 3
    assert report["counts"]["routed_count"] == 3
    assert report["counts"]["refused_count"] == 0

    decs = {d["decision_id"]: verify_routing_decision(d) for d in report["decisions"]}
    assert decs["dec-plan-1"]["chosen_endpoint"] == "frontier-planner"
    assert decs["dec-exec-1"]["chosen_endpoint"] == "fast-executor"
    assert decs["dec-triage-1"]["chosen_endpoint"] == "local-looped-llama"
    assert decs["dec-triage-1"]["ledger_debit"]["cap_pct_debit"] == 0.0
    assert decs["dec-triage-1"]["ledger_debit"]["loops_debit"] == 2
    assert decs["dec-triage-1"]["ledger_debit"]["tokens_debit"] == 1024

    assert verify_bundle(report["bundle"])["valid"] is True
    kg = export_kg_triples(report["bundle"])
    preds = {t["predicate"] for t in kg["triples"]}
    assert {"has_model_gateway", "exposes_model_endpoint", "has_routing_decision", "routed_to_endpoint", "has_decision_seal", "has_debit_digest"}.issubset(preds)

    # CLI roundtrip.
    runner = CliRunner()
    out_file = tmp_path / "gw_report.json"
    res = runner.invoke(portal_cli.cli, ["route-model", str(FIXTURES_DIR / "model_gateway_manifest.json"), "--detail", "complete", "-o", str(out_file)])
    assert res.exit_code == 0, res.output
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["bundle"]["bundle_id"].startswith("portalb:")

    # Verify debit binds cleanly to gov_core.budget_ledger (test-only import).
    if str(GOV_TOOLS_DIR) not in sys.path:
        sys.path.insert(0, str(GOV_TOOLS_DIR))
    from gov_core.budget_ledger import compute_debit_digest, evaluate_budget_ledger  # noqa: E402
    from gov_core.envelope import canonical_json as gov_canonical_json, sha256_hex as gov_sha256  # noqa: E402

    rec = {
        "schema": "compose_core.receipt/1",
        "recipe_id": "model_gateway_test",
        "steps": [{"step_id": "plan", "harness": "harness-portal-hub"}],
    }
    rec_hex = gov_sha256(gov_canonical_json(rec))
    rec["receipt_id"] = "compb:" + rec_hex
    rec_digest = gov_sha256(gov_canonical_json(rec))
    debit_base = {
        "debit_id": "deb-1",
        "scope_type": "run",
        "scope_id": "Case-MG-run-1",
        "receipt_id": rec["receipt_id"],
        "step_id": "plan",
        "harness": "harness-portal-hub",
        "spend_status": "known",
        "spend_pct": decs["dec-plan-1"]["ledger_debit"]["cap_pct_debit"],
        "tokens": decs["dec-plan-1"]["ledger_debit"]["tokens_debit"],
        "loops": decs["dec-plan-1"]["ledger_debit"]["loops_debit"],
    }
    debit_base["debit_digest"] = compute_debit_digest(
        debit_id=debit_base["debit_id"],
        scope_type=debit_base["scope_type"],
        scope_id=debit_base["scope_id"],
        receipt_id=rec["receipt_id"],
        receipt_digest=rec_digest,
        spend_pct=debit_base["spend_pct"],
        tokens=debit_base["tokens"],
        loops=debit_base["loops"],
        step_id=debit_base["step_id"],
        spend_status=debit_base["spend_status"],
    )
    ledger_env = evaluate_budget_ledger({
        "budgets": [{"scope_type": "run", "scope_id": "Case-MG-run-1", "cap_pct": 100.0, "max_tokens": 100000, "max_loops": 50}],
        "receipts": [rec],
        "debits": [debit_base],
    })
    ledger_data = ledger_env["facets"]["budget_ledger"]["data"]
    assert ledger_data["violation_count"] == 0
    assert ledger_data["spend_complete"] is True
    assert ledger_data["debit_count"] == 1


# 2. Missing vs empty vs null: empty endpoints default-deny; unknown spend stays null.
def test_matrix_missing_empty_null_default_deny_and_null_spend() -> None:
    for ep_val in (None, []):
        env = evaluate_model_gateway(_base_manifest(endpoints=ep_val))
        dec = env["facets"]["model_gateway"]["data"]["decisions"][0]
        assert dec["decision"] == "refused"
        assert "empty_endpoint_list" in dec["reason_codes"]
        assert dec["absence_claimable"] is False

    # Missing/null budget_state: unknown spend stays None (NEVER 0!), no cap-metered route.
    env_nob = evaluate_model_gateway(_base_manifest(budget_state=None))
    data_nob = env_nob["facets"]["model_gateway"]["data"]
    assert data_nob["budget_state"]["cap_pct_spent"] is None
    assert data_nob["budget_state"]["cap_pct_remaining"] is None
    dec_nob = data_nob["decisions"][0]
    assert dec_nob["chosen_endpoint"] == "local-1"  # falls back only to declared local_free

    # Missing health_probes: all endpoints unknown, refuse all.
    env_noh = evaluate_model_gateway(_base_manifest(health_probes=None))
    dec_noh = env_noh["facets"]["model_gateway"]["data"]["decisions"][0]
    assert dec_noh["decision"] == "refused"
    assert "missing_health_probe" in dec_noh["reason_codes"]


# 3. Type coercion rejection (loop count, string-bool, NaN/Inf, dup JSON keys).
@pytest.mark.parametrize("bad_loop", ["2", 2.0, True, False, 0, -1, 5])
def test_matrix_loop_count_type_coercion_rejected(bad_loop: object) -> None:
    m = _base_manifest()
    m["endpoints"][2]["bounds"]["loop_count"] = bad_loop
    with pytest.raises(TargetFailure) as exc:
        evaluate_model_gateway(m)
    assert exc.value.failure_kind == "malformed"


def test_matrix_string_bools_nonfinite_and_dup_keys_rejected(tmp_path: Path) -> None:
    m1 = _base_manifest()
    m1["endpoints"][0]["vendored"] = "false"
    with pytest.raises(TargetFailure) as exc1:
        evaluate_model_gateway(m1)
    assert exc1.value.failure_kind == "malformed"

    m2 = _base_manifest()
    m2["endpoints"][0]["in_place"] = "true"
    with pytest.raises(TargetFailure) as exc2:
        evaluate_model_gateway(m2)
    assert exc2.value.failure_kind == "malformed"

    for tok in ("NaN", "Infinity", "-Infinity"):
        p = tmp_path / f"bad_{tok}.json"
        p.write_text(f'{{"endpoints": [], "budget_state": {{"cap_pct_limit": {tok}}}}}', encoding="utf-8")
        with pytest.raises(TargetFailure) as exc_nf:
            evaluate_model_gateway(p)
        assert exc_nf.value.failure_kind == "malformed"

    dup = tmp_path / "dup.json"
    dup.write_text('{"gateway_id": "a", "gateway_id": "b", "endpoints": []}', encoding="utf-8")
    with pytest.raises(TargetFailure) as exc_dup:
        evaluate_model_gateway(dup)
    assert exc_dup.value.failure_kind == "conflict"


# 4. Unknown task class, unknown endpoint kind, unknown cost class.
def test_matrix_unknown_task_kind_and_cost_class_never_default_frontier() -> None:
    env_tc = evaluate_model_gateway(_base_manifest(requests=[{"decision_id": "dt1", "task_class": "mystery-task", "requested_tokens": 512}]))
    dec_tc = env_tc["facets"]["model_gateway"]["data"]["decisions"][0]
    assert dec_tc["decision"] == "refused"
    assert "unknown_task_class" in dec_tc["reason_codes"]

    m_unk = _base_manifest()
    m_unk["endpoints"][0]["kind"] = "magic_cloud"
    m_unk["endpoints"][1]["cost_class"] = "mystery_free"
    env_unk = evaluate_model_gateway(m_unk)
    data_unk = env_unk["facets"]["model_gateway"]["data"]
    assert data_unk["counts"]["unknown_endpoint_count"] == 2
    assert data_unk["decisions"][0]["chosen_endpoint"] == "local-1"


# 5. Over-budget, budget-unknown, health-unreachable, health-stale.
def test_matrix_over_budget_unreachable_and_stale_health_fallback_only_declared() -> None:
    # Over-budget routes to declared local fallback (never cap_metered).
    m_over = _base_manifest()
    m_over["budget_state"]["cap_pct_spent"] = 99.0
    dec_over = evaluate_model_gateway(m_over)["facets"]["model_gateway"]["data"]["decisions"][0]
    assert dec_over["chosen_endpoint"] == "local-1"
    assert dec_over["cost_class"] == "local_free"

    # Over-budget with NO declared fallback -> refused (does not jump to undeclared local-1!).
    m_nofb = _base_manifest()
    m_nofb["budget_state"]["cap_pct_spent"] = 99.0
    m_nofb["endpoints"][0]["fallbacks"] = []
    dec_nofb = evaluate_model_gateway(m_nofb)["facets"]["model_gateway"]["data"]["decisions"][0]
    assert dec_nofb["decision"] == "refused"
    assert "over_budget" in dec_nofb["reason_codes"]

    # Stale probe (>300s old) -> frontier/exec skipped, routes only to fresh healthy local-1.
    m_stale = _base_manifest()
    m_stale["health_probes"]["frontier-1"]["probed_at_utc"] = "2026-12-25T15:40:00Z"
    m_stale["health_probes"]["exec-1"]["status"] = "unreachable"
    dec_stale = evaluate_model_gateway(m_stale)["facets"]["model_gateway"]["data"]["decisions"][0]
    assert dec_stale["chosen_endpoint"] == "local-1"


# 6. Forged, re-sealed inconsistent, replayed, expired, and wrong task/target decisions.
def test_matrix_forgery_reseal_replay_expiry_and_wrong_target_rejected() -> None:
    env = evaluate_model_gateway(_base_manifest())
    dec = env["facets"]["model_gateway"]["data"]["decisions"][0]

    # Forged decision with no seal.
    with pytest.raises(TargetFailure) as exc1:
        verify_routing_decision({"schema": MODEL_ROUTING_DECISION_SCHEMA, "decision_id": "forged", "decision": "routed"})
    assert exc1.value.failure_kind == "integrity"

    # Re-sealed inconsistent: cap_metered claimed routed while budget_status="unknown".
    bad = copy.deepcopy(dec)
    bad["budget_status"] = "unknown"
    bad["decision_seal"] = compute_decision_seal(bad)
    with pytest.raises(TargetFailure) as exc2:
        verify_routing_decision(bad)
    assert exc2.value.failure_kind == "integrity"

    # Replay rejection via seen_decision_ids.
    seen: set[str] = set()
    record_completion_debit(dec, receipt_digest=VALID_RECEIPT, actual_tokens=1024, actual_loops=1, actual_cap_pct=4.5, seen_decision_ids=seen, as_of_utc="2026-12-25T16:01:00Z")
    with pytest.raises(TargetFailure) as exc_rep:
        verify_routing_decision(dec, seen_decision_ids=seen)
    assert exc_rep.value.failure_kind == "conflict"

    # Expired decision rejected.
    with pytest.raises(TargetFailure) as exc_exp:
        verify_routing_decision(dec, as_of_utc="2026-12-25T17:00:00Z")
    assert exc_exp.value.failure_kind == "integrity"

    # Wrong task/target rejected.
    with pytest.raises(TargetFailure) as exc_tc:
        verify_routing_decision(dec, expected_task_class="triage")
    assert exc_tc.value.failure_kind == "conflict"
    with pytest.raises(TargetFailure) as exc_tg:
        verify_routing_decision(dec, expected_target="Other-Target")
    assert exc_tg.value.failure_kind == "conflict"


# 7. Allowlist cannot be bypassed by second/third hop in fallback chain.
def test_matrix_allowlist_checked_on_every_fallback_hop() -> None:
    m = _base_manifest(allowlist=["frontier-1", "local-1"])
    m["health_probes"]["frontier-1"]["status"] = "unreachable"
    # Hop 0 (frontier-1) unreachable -> hop 1 (exec-1) healthy BUT NOT in allowlist -> MUST skip to hop 2 (local-1)!
    dec = evaluate_model_gateway(m)["facets"]["model_gateway"]["data"]["decisions"][0]
    assert dec["chosen_endpoint"] == "local-1"
    hop_map = {t["endpoint"]: t["reasons"] for t in dec["fallback_chain_trace"]}
    assert "blocked_by_allowlist" in hop_map["exec-1"]


# 8. URL traversal, non-loopback local, and SSRF literal-IP rejection.
@pytest.mark.parametrize(
    ("kind", "bad_url"),
    [
        ("local", "https://remote.example/v1"),
        ("local", "http://10.0.0.5:11434/v1"),
        ("local", "http://127.0.0.1:11434/v1/..;/secret"),
        ("frontier", "http://api.frontier.example/v1"),
        ("frontier", "https://127.0.0.1/v1"),
        ("frontier", "https://169.254.169.254/latest/meta-data"),
        ("frontier", "https://10.0.0.1/v1"),
        ("frontier", "https://[::ffff:127.0.0.1]/v1"),
        ("frontier", "https://2130706433/v1"),
        ("executor", "https://user:pass@api.executor.example/v1"),
    ],
)
def test_matrix_url_traversal_nonloopback_local_and_ssrf_rejected(kind: str, bad_url: str) -> None:
    m = _base_manifest()
    m["endpoints"][0]["kind"] = kind
    m["endpoints"][0]["endpoint_url"] = bad_url
    with pytest.raises(TargetFailure) as exc:
        evaluate_model_gateway(m)
    assert exc.value.failure_kind in {"policy", "access", "malformed"}


# 9. Duplicate endpoint labels & duplicate decision IDs rejected.
def test_matrix_duplicate_labels_and_decision_ids_rejected() -> None:
    m_lbl = _base_manifest()
    m_lbl["endpoints"].append(copy.deepcopy(m_lbl["endpoints"][0]))
    with pytest.raises(TargetFailure) as exc1:
        evaluate_model_gateway(m_lbl)
    assert exc1.value.failure_kind == "conflict"

    m_did = _base_manifest()
    m_did["requests"].append(copy.deepcopy(m_did["requests"][0]))
    with pytest.raises(TargetFailure) as exc2:
        evaluate_model_gateway(m_did)
    assert exc2.value.failure_kind == "conflict"

    m_prior = _base_manifest(prior_decision_ids=["d1"])
    with pytest.raises(TargetFailure) as exc3:
        evaluate_model_gateway(m_prior)
    assert exc3.value.failure_kind == "conflict"


# 10. Unknown manifest keys & typo'd bound keys surface (never vanish or become unbounded).
def test_matrix_unknown_manifest_and_typo_bound_keys() -> None:
    m = _base_manifest(allow_unknow="x")
    m["endpoints"][0]["bounds"]["max_tokns"] = 9999
    del m["endpoints"][0]["bounds"]["max_tokens"]
    data = evaluate_model_gateway(m)["facets"]["model_gateway"]["data"]
    assert "manifest.allow_unknow" in data["unknown_keys"]
    assert "endpoints[0].bounds.max_tokns" in data["unknown_keys"]
    assert data["endpoints"][0]["bounds_status"] == "unknown"
    assert data["decisions"][0]["chosen_endpoint"] != "frontier-1"


# 11. Startup-bound local loop control honesty & cost accounting (cap without receipt cannot debit).
def test_matrix_startup_bound_loops_and_cap_debit_requires_receipt() -> None:
    m = _base_manifest(requests=[
        {"decision_id": "dl1", "task_class": "triage", "requested_tokens": 512, "requested_loops": 4},
        {"decision_id": "dc-norec", "task_class": "plan", "preferred_endpoint": "frontier-1", "requested_tokens": 512, "estimated_cap_pct": 2.0, "receipt_digest": None},
    ])
    m["endpoints"][2]["loop_control"] = "per_request"  # claims per-request on llama.cpp!
    m["endpoints"][0]["fallbacks"] = []
    decs = evaluate_model_gateway(m)["facets"]["model_gateway"]["data"]["decisions"]
    dl, dc = decs[0], decs[1]
    assert dl["chosen_endpoint"] == "local-1"
    assert dl["applied_bounds"]["loop_count"] == 2
    assert dl["applied_bounds"]["loop_control"] == "startup_bound"
    assert "startup_bound_loop_control_enforced" in dl["reason_codes"]
    assert dl["startup_bound_loop_limitation"] is not None
    assert dl["ledger_debit"]["cap_pct_debit"] == 0.0
    assert dl["ledger_debit"]["loops_debit"] == 2
    assert dl["ledger_debit"]["tokens_debit"] == 512

    assert dc["decision"] == "refused"
    assert "missing_receipt_digest_for_cap_debit" in dc["reason_codes"]
    assert dc["ledger_debit"]["debit_allowed"] is False

    # Even given a valid cap decision, record_completion_debit refuses missing receipt_digest.
    good_cap = evaluate_model_gateway(_base_manifest())["facets"]["model_gateway"]["data"]["decisions"][0]
    with pytest.raises(TargetFailure) as exc_deb:
        record_completion_debit(good_cap, receipt_digest=None, actual_tokens=500, actual_loops=1, actual_cap_pct=2.0)
    assert exc_deb.value.failure_kind == "integrity"


# 12. Connections fabric health honesty for model_gateway (unreachable when loopback offline).
def test_matrix_model_gateway_connection_health_offline_honesty(tmp_path: Path) -> None:
    reg = {
        "schema": "portal_core.connections/1",
        "root_count": 0,
        "connection_count": 1,
        "roots": [],
        "connections": [
            {
                "name": "fleet-model-gateway",
                "ref": "conn:fleet-model-gateway",
                "kind": "model_gateway",
                "external": True,
                "in_place": True,
                "vendored": False,
                "transport": "loopback_http",
                "endpoint": "http://127.0.0.1:1",
                "read_only": True,
                "bounds": {"timeout_s": 0.2, "loop_count": 2, "max_loops": 4},
                "expected_sha256": None,
            }
        ],
    }
    (tmp_path / "connections.json").write_text(json.dumps(reg), encoding="utf-8")
    h = connections_health(tmp_path)
    assert h["connection_count"] == 1
    assert h["unreachable_count"] == 1
    assert h["failed_count"] == 0
    assert h["results"][0]["status"] == "unreachable"

    adapted = adapt_connection(tmp_path, "conn:fleet-model-gateway", output_port="model_gateway/1")
    assert adapted["schema"] == MODEL_GATEWAY_PORT_SCHEMA
    assert adapted["status"] == "unreachable"
    assert adapted["live_inference_path"] is False
    assert adapted["absence_claimable"] is False


# 13. Fix round: empty allowlist deny-all (gateway + request + disjoint intersection).
def test_matrix_empty_allowlist_deny_all_gateway_and_request() -> None:
    # Gateway allowlist: [] denies all routing.
    d_gw = evaluate_model_gateway(_base_manifest(allowlist=[]))["facets"]["model_gateway"]["data"]["decisions"][0]
    assert d_gw["decision"] == "refused"
    assert d_gw["allowlist_active"] is True
    assert d_gw["effective_allowlist"] == []
    assert "blocked_by_allowlist" in d_gw["reason_codes"]
    assert "empty_allowlist_deny_all" in d_gw["reason_codes"]

    # Request allowlist: [] denies that request even when gateway has no allowlist.
    m_req = _base_manifest(requests=[
        {"decision_id": "d-empty-req", "task_class": "plan", "requested_tokens": 512, "estimated_cap_pct": 1.0, "receipt_digest": VALID_RECEIPT, "allowlist": []},
        {"decision_id": "d-ok-req", "task_class": "triage", "requested_tokens": 512},
    ])
    decs = evaluate_model_gateway(m_req)["facets"]["model_gateway"]["data"]["decisions"]
    assert decs[0]["decision"] == "refused"
    assert decs[0]["allowlist_active"] is True
    assert "empty_allowlist_deny_all" in decs[0]["reason_codes"]
    assert decs[1]["decision"] == "routed"

    # Disjoint gateway + request allowlist intersection -> [] -> deny-all.
    m_disjoint = _base_manifest(
        allowlist=["frontier-1"],
        requests=[{"decision_id": "d-disjoint", "task_class": "plan", "requested_tokens": 512, "estimated_cap_pct": 1.0, "receipt_digest": VALID_RECEIPT, "allowlist": ["local-1"]}],
    )
    d_dis = evaluate_model_gateway(m_disjoint)["facets"]["model_gateway"]["data"]["decisions"][0]
    assert d_dis["decision"] == "refused"
    assert d_dis["allowlist_active"] is True
    assert d_dis["effective_allowlist"] == []
    assert "empty_allowlist_deny_all" in d_dis["reason_codes"]

    # Re-sealed inconsistent decision with allowlist_active=True & effective_allowlist=[] claiming routed -> rejected.
    good = evaluate_model_gateway(_base_manifest())["facets"]["model_gateway"]["data"]["decisions"][0]
    bad = copy.deepcopy(good)
    bad["allowlist_active"] = True
    bad["effective_allowlist"] = []
    bad["decision_seal"] = compute_decision_seal(bad)
    with pytest.raises(TargetFailure) as exc:
        verify_routing_decision(bad)
    assert exc.value.failure_kind == "integrity"


# 14. Fix round: cumulative budget reservation across batch (cap, loops, tokens).
def test_matrix_cumulative_reservation_across_batch() -> None:
    # Cap reservation: 8.0% remaining; first 5.0% routes frontier, second 5.0% exceeds 3.0% remaining -> falls back local.
    m_cap = _base_manifest(requests=[
        {"decision_id": "cap-1", "task_class": "plan", "requested_tokens": 1024, "estimated_cap_pct": 5.0, "receipt_digest": VALID_RECEIPT},
        {"decision_id": "cap-2", "task_class": "plan", "requested_tokens": 1024, "estimated_cap_pct": 5.0, "receipt_digest": VALID_RECEIPT},
    ])
    m_cap["budget_state"]["cap_pct_spent"] = 92.0
    env_cap = evaluate_model_gateway(m_cap)
    data_cap = env_cap["facets"]["model_gateway"]["data"]
    assert data_cap["decisions"][0]["chosen_endpoint"] == "frontier-1"
    assert data_cap["decisions"][1]["chosen_endpoint"] == "local-1"
    assert data_cap["budget_state"]["cap_pct_remaining"] == 8.0
    assert data_cap["post_batch_budget_state"]["cap_pct_remaining"] == 3.0

    # Loop reservation across local_free requests: 4 remaining -> 2 + 2 routed, 3rd refused (over_budget_loops).
    m_loops = _base_manifest(requests=[
        {"decision_id": "lp-1", "task_class": "triage", "requested_tokens": 256},
        {"decision_id": "lp-2", "task_class": "triage", "requested_tokens": 256},
        {"decision_id": "lp-3", "task_class": "triage", "requested_tokens": 256},
    ])
    m_loops["budget_state"]["max_loops"] = 10
    m_loops["budget_state"]["loops_spent"] = 6
    decs_lp = evaluate_model_gateway(m_loops)["facets"]["model_gateway"]["data"]["decisions"]
    assert decs_lp[0]["decision"] == "routed"
    assert decs_lp[1]["decision"] == "routed"
    assert decs_lp[2]["decision"] == "refused"
    assert "over_budget_loops" in decs_lp[2]["reason_codes"]

    # Token reservation across local_free requests: 2500 remaining -> 1024 + 1024 routed, 3rd refused (over_budget_tokens).
    m_toks = _base_manifest(requests=[
        {"decision_id": "tk-1", "task_class": "triage", "requested_tokens": 1024},
        {"decision_id": "tk-2", "task_class": "triage", "requested_tokens": 1024},
        {"decision_id": "tk-3", "task_class": "triage", "requested_tokens": 1024},
    ])
    m_toks["budget_state"]["max_tokens"] = 3000
    m_toks["budget_state"]["tokens_spent"] = 500
    decs_tk = evaluate_model_gateway(m_toks)["facets"]["model_gateway"]["data"]["decisions"]
    assert decs_tk[0]["decision"] == "routed"
    assert decs_tk[1]["decision"] == "routed"
    assert decs_tk[2]["decision"] == "refused"
    assert "over_budget_tokens" in decs_tk[2]["reason_codes"]


# 15. Fix round: local_free only permitted for loopback local endpoints.
@pytest.mark.parametrize(
    ("kind", "url"),
    [
        ("frontier", "https://api.frontier.example/v1"),
        ("executor", "https://api.executor.example/v1"),
        ("unknown_kind", "https://api.other.example/v1"),
        ("local", "https://remote.example/v1"),
    ],
)
def test_matrix_local_free_only_for_loopback_local_endpoints(kind: str, url: str) -> None:
    m = _base_manifest()
    m["endpoints"][0]["kind"] = kind
    m["endpoints"][0]["endpoint_url"] = url
    m["endpoints"][0]["cost_class"] = "local_free"
    with pytest.raises(TargetFailure) as exc:
        evaluate_model_gateway(m)
    assert exc.value.failure_kind == "policy"


def test_matrix_resealed_local_free_nonlocal_kind_rejected() -> None:
    dec = evaluate_model_gateway(_base_manifest(requests=[{"decision_id": "lf1", "task_class": "triage", "requested_tokens": 512}]))["facets"]["model_gateway"]["data"]["decisions"][0]
    bad = copy.deepcopy(dec)
    bad["endpoint_kind"] = "frontier"
    bad["decision_seal"] = compute_decision_seal(bad)
    with pytest.raises(TargetFailure) as exc:
        verify_routing_decision(bad)
    assert exc.value.failure_kind == "integrity"


# 16. Fix round: completion debit bounded by decision estimate.
def test_matrix_completion_debit_bounded_by_decision_estimate() -> None:
    decs = evaluate_model_gateway(_base_manifest(requests=[
        {"decision_id": "bd-cap", "task_class": "plan", "requested_tokens": 1024, "estimated_cap_pct": 5.0, "receipt_digest": VALID_RECEIPT},
        {"decision_id": "bd-loc", "task_class": "triage", "requested_tokens": 512},
    ]))["facets"]["model_gateway"]["data"]["decisions"]
    cap_dec, loc_dec = decs[0], decs[1]

    # cap_metered overrun rejected.
    with pytest.raises(TargetFailure) as e1:
        record_completion_debit(cap_dec, receipt_digest=VALID_RECEIPT, actual_tokens=1024, actual_loops=1, actual_cap_pct=5.1)
    assert e1.value.failure_kind == "policy"
    with pytest.raises(TargetFailure) as e2:
        record_completion_debit(cap_dec, receipt_digest=VALID_RECEIPT, actual_tokens=1025, actual_loops=1, actual_cap_pct=4.5)
    assert e2.value.failure_kind == "policy"
    with pytest.raises(TargetFailure) as e3:
        record_completion_debit(cap_dec, receipt_digest=VALID_RECEIPT, actual_tokens=1000, actual_loops=2, actual_cap_pct=4.5)
    assert e3.value.failure_kind == "policy"

    # Under/at estimate succeeds.
    ok_cap = record_completion_debit(cap_dec, receipt_digest=VALID_RECEIPT, actual_tokens=900, actual_loops=1, actual_cap_pct=4.5)
    assert ok_cap["cap_pct_debit"] == 4.5
    assert ok_cap["tokens_debit"] == 900

    # local_free overrun rejected.
    with pytest.raises(TargetFailure) as e4:
        record_completion_debit(loc_dec, receipt_digest=None, actual_tokens=513, actual_loops=2, actual_cap_pct=0.0)
    assert e4.value.failure_kind == "policy"
    with pytest.raises(TargetFailure) as e5:
        record_completion_debit(loc_dec, receipt_digest=None, actual_tokens=512, actual_loops=3, actual_cap_pct=0.0)
    assert e5.value.failure_kind == "policy"
    with pytest.raises(TargetFailure) as e6:
        record_completion_debit(loc_dec, receipt_digest=None, actual_tokens=512, actual_loops=2, actual_cap_pct=0.1)
    assert e6.value.failure_kind == "integrity"

    ok_loc = record_completion_debit(loc_dec, receipt_digest=None, actual_tokens=512, actual_loops=2, actual_cap_pct=0.0)
    assert ok_loc["cap_pct_debit"] == 0.0
    assert ok_loc["loops_debit"] == 2


# 17. Decepticon #3 integration: declared step_budget bound & governed_run invariant.
def test_matrix_step_budget_bound_and_governed_run_invariant() -> None:
    # Missing step_budget -> governed_run=False (never claims governed run with unknown budget).
    m_no_sb = _base_manifest()
    d_no_sb = evaluate_model_gateway(m_no_sb)["facets"]["model_gateway"]["data"]["decisions"][0]
    assert d_no_sb["decision"] == "routed"
    assert d_no_sb["step_budget_status"] == "unknown"
    assert d_no_sb["governed_run"] is False
    verify_routing_decision(d_no_sb)

    # Declared step_budget + known within_budget -> governed_run=True.
    m_sb = _base_manifest(step_budget={"max_steps": 10, "soft_warn_fraction": 0.8, "steps_used": 2})
    env_sb = evaluate_model_gateway(m_sb)
    d_sb = env_sb["facets"]["model_gateway"]["data"]["decisions"][0]
    assert d_sb["decision"] == "routed"
    assert d_sb["step_budget_status"] == "declared"
    assert d_sb["governed_run"] is True
    assert d_sb["applied_bounds"]["step_budget"]["max_steps"] == 10
    assert d_sb["applied_bounds"]["step_budget"]["steps_remaining"] == 8.0
    assert d_sb["applied_bounds"]["step_budget"]["phase"] == "normal"
    verify_routing_decision(d_sb)

    # Unknown fleet budget_state + declared step_budget -> governed_run=False.
    m_unk_fleet = _base_manifest(
        step_budget={"max_steps": 10, "steps_used": 1},
        budget_state={"spend_coverage": "unknown"},
        requests=[{"decision_id": "uf-1", "task_class": "triage", "requested_tokens": 512}],
    )
    d_uf = evaluate_model_gateway(m_unk_fleet)["facets"]["model_gateway"]["data"]["decisions"][0]
    assert d_uf["budget_status"] == "unknown"
    assert d_uf["governed_run"] is False

    # Exhausted step_budget refuses route with step_budget_exhausted.
    m_exh = _base_manifest(step_budget={"max_steps": 5, "steps_used": 5})
    d_exh = evaluate_model_gateway(m_exh)["facets"]["model_gateway"]["data"]["decisions"][0]
    assert d_exh["decision"] == "refused"
    assert d_exh["step_budget_status"] == "exhausted"
    assert d_exh["governed_run"] is False
    assert "step_budget_exhausted" in d_exh["reason_codes"]

    # Policy abuse: unknown keys, soft_warn=0.999999, request raising max_steps, bad types.
    for bad_sb in (
        {"max_steps": 5, "allow_overrun": True},
        {"max_steps": 5, "unlimited": True},
        {"max_steps": 5, "disable_wrap_up": True},
        {"max_steps": 5, "soft_warn_fraction": 0.999999},
        {"max_steps": True},
        {"max_steps": "5"},
        {"max_steps": 0},
        {"max_steps": -2},
    ):
        with pytest.raises(TargetFailure):
            evaluate_model_gateway(_base_manifest(step_budget=bad_sb))

    m_raise = _base_manifest(
        step_budget={"max_steps": 5},
        requests=[{"decision_id": "rs-1", "task_class": "triage", "requested_tokens": 512, "step_budget": {"max_steps": 20}}],
    )
    with pytest.raises(TargetFailure) as exc_raise:
        evaluate_model_gateway(m_raise)
    assert exc_raise.value.failure_kind == "policy"

    # Re-sealed forgery claiming governed_run=True with unknown step budget -> rejected.
    bad_forge = copy.deepcopy(d_no_sb)
    bad_forge["governed_run"] = True
    bad_forge["decision_seal"] = compute_decision_seal(bad_forge)
    with pytest.raises(TargetFailure) as exc_fg:
        verify_routing_decision(bad_forge)
    assert exc_fg.value.failure_kind == "integrity"

    # KG export emits governed_run and step_budget predicates verbatim.
    core_bundle = {
        "schema": "portal_core.bundle/2",
        "evidence_format": 2,
        "harness": "harness-portal-hub",
        "case_id": "Case-MG-SB",
        "envelope_count": 1,
        "envelopes": [env_sb],
    }
    from portal_core.pipeline import export_kg_triples

    triples = export_kg_triples(core_bundle)["triples"]
    preds = {t["predicate"] for t in triples}
    assert {"has_governed_run", "has_step_budget_status", "has_step_budget_max_steps"}.issubset(preds)
