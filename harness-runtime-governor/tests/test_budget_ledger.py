"""Tests for pure-stdlib gov_core.budget_ledger fleet budget ledger & negative guards."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
CLI_SCRIPT = HARNESS_ROOT / ".agents" / "skills" / "shim-harness-governor" / "scripts" / "gov_cli.py"
FIXTURES_DIR = HARNESS_ROOT / "fixtures"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from gov_core import (
    BUDGET_LEDGER_SCHEMA,
    BUDGET_REPORT_SCHEMA,
    TargetFailure,
    canonical_json,
    compute_debit_digest,
    evaluate_budget_ledger,
    export_knowledge_graph_triples,
    inspect_gov_bundle,
    pack_gov_bundle,
    receipt_canonical_digest,
    run_budget_ledger_manifest,
    sha256_hex,
)


def _sealed_compose_receipt(steps: list[dict], *, recipe_id: str = "generic-recipe") -> dict:
    core = {
        "schema": "compose_core.receipt/1",
        "recipe_id": recipe_id,
        "step_count": len(steps),
        "steps": steps,
    }
    return {**core, "receipt_id": "compb:" + sha256_hex(canonical_json(core))}


def _sealed_payload_receipt(payload: dict, *, prefix: str = "recb") -> dict:
    digest = sha256_hex(canonical_json(payload))
    return {
        "schema": "generic_receipt/1",
        "receipt_id": f"{prefix}:{digest}",
        "sha256": digest,
        "payload": payload,
    }


def _bound_debit(
    *,
    debit_id: str,
    scope_type: str,
    scope_id: str,
    receipt: dict,
    spend_pct: float | None = None,
    tokens: int | None = None,
    loops: int | None = None,
    step_id: str | None = None,
    label: str | None = None,
    spend_status: str | None = None,
) -> dict:
    rec_digest = receipt_canonical_digest(receipt)
    rid = receipt["receipt_id"]
    out: dict = {
        "debit_id": debit_id,
        "scope_type": scope_type,
        "scope_id": scope_id,
        "receipt_id": rid,
        "spend_pct": spend_pct,
        "tokens": tokens,
        "loops": loops,
        "debit_digest": compute_debit_digest(
            debit_id=debit_id,
            scope_type=scope_type,
            scope_id=scope_id,
            receipt_id=rid,
            receipt_digest=rec_digest,
            spend_pct=spend_pct,
            tokens=tokens,
            loops=loops,
            step_id=step_id,
        ),
    }
    if step_id is not None:
        out["step_id"] = step_id
    if label is not None:
        out["label"] = label
    if spend_status is not None:
        out["spend_status"] = spend_status
    return out


def _base_spec() -> tuple[dict, dict]:
    rec = _sealed_compose_receipt([
        {"step_id": "step-1", "harness": "harness-alpha", "args": ["analyze"]},
        {"step_id": "step-2", "harness": "harness-beta", "args": ["verify"]},
    ])
    spec = {
        "ledger_id": "ledger-test-01",
        "label": "Generic fleet budget test",
        "receipts": [rec],
        "budgets": [
            {"scope_type": "harness", "scope_id": "harness-alpha", "cap_pct": 50.0, "max_tokens": 1000, "max_loops": 5},
            {"scope_type": "harness", "scope_id": "harness-beta", "cap_pct": 50.0, "max_tokens": 1000, "max_loops": 5},
            {"scope_type": "run", "scope_id": "run-001", "cap_pct": 100.0, "max_tokens": 2000, "max_loops": 10},
        ],
        "debits": [
            _bound_debit(debit_id="d1", scope_type="harness", scope_id="harness-alpha", receipt=rec, step_id="step-1", spend_pct=25.0, tokens=400, loops=2),
            _bound_debit(debit_id="d2", scope_type="harness", scope_id="harness-beta", receipt=rec, step_id="step-2", spend_pct=20.0, tokens=300, loops=1),
            _bound_debit(debit_id="d3", scope_type="run", scope_id="run-001", receipt=rec, step_id="step-1", spend_pct=25.0, tokens=400, loops=2),
            _bound_debit(debit_id="d4", scope_type="run", scope_id="run-001", receipt=rec, step_id="step-2", spend_pct=20.0, tokens=300, loops=1),
        ],
    }
    return spec, rec


def _bal(data: dict, scope_type: str, scope_id: str) -> dict:
    return next(b for b in data["balances"] if b["scope_type"] == scope_type and b["scope_id"] == scope_id)


def test_complete_ledger_exact_balances_and_boundary_pass() -> None:
    spec, rec = _base_spec()
    spec["debits"][0] = _bound_debit(
        debit_id="d1",
        scope_type="harness",
        scope_id="harness-alpha",
        receipt=rec,
        step_id="step-1",
        spend_pct=50.0,
        tokens=1000,
        loops=5,
    )
    spec["debits"][2] = _bound_debit(
        debit_id="d3",
        scope_type="run",
        scope_id="run-001",
        receipt=rec,
        step_id="step-1",
        spend_pct=50.0,
        tokens=1000,
        loops=5,
    )
    env = evaluate_budget_ledger(spec)
    facet = env["facets"]["budget_ledger"]
    data = facet["data"]
    assert data["schema"] == BUDGET_LEDGER_SCHEMA
    assert data["status"] == "within_budget"
    assert data["spend_complete"] is True
    assert data["absence_claimable"] is True
    assert data["data_only"] is True
    assert data["executable"] is False
    assert facet["coverage"]["status"] == "complete"
    assert facet["coverage"]["absence_claimable"] is True

    alpha = _bal(data, "harness", "harness-alpha")
    assert alpha["balance_known"] is True
    assert alpha["dimensions"]["cap_pct"]["remaining"] == 0.0
    assert alpha["dimensions"]["cap_pct"]["utilization_pct"] == 100.0
    assert alpha["dimensions"]["max_tokens"]["remaining"] == 0
    assert alpha["dimensions"]["max_loops"]["remaining"] == 0


def test_payload_sealed_receipt_supported() -> None:
    rec = _sealed_payload_receipt({"run": "run-payload-01", "note": "synthetic"})
    spec = {
        "ledger_id": "ledger-payload-01",
        "receipts": [rec],
        "budgets": [{"scope_type": "run", "scope_id": "run-payload-01", "max_tokens": 500}],
        "debits": [
            _bound_debit(debit_id="dp-1", scope_type="run", scope_id="run-payload-01", receipt=rec, tokens=125),
        ],
    }
    data = evaluate_budget_ledger(spec)["facets"]["budget_ledger"]["data"]
    assert data["spend_complete"] is True
    assert _bal(data, "run", "run-payload-01")["dimensions"]["max_tokens"]["remaining"] == 375


def test_float_cap_pct_exact_sum_no_false_over_budget() -> None:
    rec = _sealed_compose_receipt([
        {"step_id": "s1", "harness": "harness-alpha"},
        {"step_id": "s2", "harness": "harness-alpha"},
        {"step_id": "s3", "harness": "harness-alpha"},
    ])
    spec = {
        "ledger_id": "ledger-float-sum",
        "receipts": [rec],
        "budgets": [{"scope_type": "harness", "scope_id": "harness-alpha", "cap_pct": 100.0}],
        "debits": [
            _bound_debit(debit_id="f1", scope_type="harness", scope_id="harness-alpha", receipt=rec, step_id="s1", spend_pct=33.3),
            _bound_debit(debit_id="f2", scope_type="harness", scope_id="harness-alpha", receipt=rec, step_id="s2", spend_pct=33.3),
            _bound_debit(debit_id="f3", scope_type="harness", scope_id="harness-alpha", receipt=rec, step_id="s3", spend_pct=33.4),
        ],
    }
    data = evaluate_budget_ledger(spec)["facets"]["budget_ledger"]["data"]
    assert _bal(data, "harness", "harness-alpha")["dimensions"]["cap_pct"]["remaining"] == 0.0


def test_balance_and_coverage_honesty_unknown_spend_not_zero() -> None:
    rec = _sealed_compose_receipt([
        {"step_id": "step-1", "harness": "harness-alpha"},
        {"step_id": "step-2", "harness": "harness-beta"},
    ])
    spec = {
        "ledger_id": "ledger-honesty",
        "receipts": [rec],
        "budgets": [
            {"scope_type": "harness", "scope_id": "harness-alpha", "max_tokens": 1000, "max_loops": 5},
            {"scope_type": "harness", "scope_id": "harness-beta", "max_tokens": 1000, "max_loops": 5},
        ],
        "debits": [
            _bound_debit(debit_id="h1", scope_type="harness", scope_id="harness-alpha", receipt=rec, step_id="step-1", tokens=None, loops=1),
            _bound_debit(debit_id="h2", scope_type="harness", scope_id="harness-beta", receipt=rec, step_id="step-2", tokens=200, loops=1),
            _bound_debit(debit_id="h3", scope_type="harness", scope_id="harness-beta", receipt=rec, step_id="step-2", tokens=None, loops=1),
        ],
    }
    env = evaluate_budget_ledger(spec)
    data = env["facets"]["budget_ledger"]["data"]
    assert data["spend_complete"] is False
    assert data["absence_claimable"] is False
    assert env["facets"]["budget_ledger"]["coverage"]["status"] == "partial"

    alpha_tok = _bal(data, "harness", "harness-alpha")["dimensions"]["max_tokens"]
    assert alpha_tok["known_spend"] is None  # NEVER 0!
    assert alpha_tok["remaining"] is None
    assert alpha_tok["utilization_pct"] is None
    assert alpha_tok["balance_known"] is False
    assert alpha_tok["spend_status"] == "unknown"

    beta_tok = _bal(data, "harness", "harness-beta")["dimensions"]["max_tokens"]
    assert beta_tok["known_spend"] == 200
    assert beta_tok["remaining"] is None
    assert beta_tok["balance_known"] is False
    assert beta_tok["spend_status"] == "partial"


def test_uncovered_receipt_step_marks_partial_and_not_absence_claimable() -> None:
    rec = _sealed_compose_receipt([
        {"step_id": "step-1", "harness": "harness-alpha"},
        {"step_id": "step-2", "harness": "harness-beta"},
    ])
    spec = {
        "ledger_id": "ledger-uncovered-step",
        "receipts": [rec],
        "budgets": [{"scope_type": "harness", "scope_id": "harness-alpha", "max_tokens": 1000}],
        "debits": [
            _bound_debit(debit_id="u1", scope_type="harness", scope_id="harness-alpha", receipt=rec, step_id="step-1", tokens=100),
        ],
    }
    env = evaluate_budget_ledger(spec)
    data = env["facets"]["budget_ledger"]["data"]
    assert len(data["uncovered_receipt_steps"]) == 1
    assert data["uncovered_receipt_steps"][0]["step_id"] == "step-2"
    assert data["spend_complete"] is False
    assert data["absence_claimable"] is False
    assert env["facets"]["budget_ledger"]["coverage"]["status"] == "partial"


def test_expected_debit_count_unmet_marks_balance_unknown() -> None:
    rec = _sealed_compose_receipt([{"step_id": "step-1", "harness": "harness-alpha"}])
    spec = {
        "ledger_id": "ledger-missing-debit",
        "receipts": [rec],
        "budgets": [{"scope_type": "harness", "scope_id": "harness-alpha", "max_tokens": 1000, "expected_debit_count": 2}],
        "debits": [
            _bound_debit(debit_id="m1", scope_type="harness", scope_id="harness-alpha", receipt=rec, step_id="step-1", tokens=100),
        ],
    }
    data = evaluate_budget_ledger(spec)["facets"]["budget_ledger"]["data"]
    bal = _bal(data, "harness", "harness-alpha")
    assert bal["missing_debit_count"] == 1
    assert bal["balance_known"] is False
    assert bal["dimensions"]["max_tokens"]["remaining"] is None
    assert data["absence_claimable"] is False


def test_spend_status_unknown_with_zero_rejected() -> None:
    rec = _sealed_compose_receipt([{"step_id": "step-1", "harness": "harness-alpha"}])
    spec = {
        "ledger_id": "ledger-fake-zero",
        "receipts": [rec],
        "budgets": [{"scope_type": "harness", "scope_id": "harness-alpha", "max_tokens": 1000}],
        "debits": [
            _bound_debit(
                debit_id="z1",
                scope_type="harness",
                scope_id="harness-alpha",
                receipt=rec,
                step_id="step-1",
                tokens=0,
                spend_status="unknown",
            ),
        ],
    }
    with pytest.raises(TargetFailure) as exc:
        evaluate_budget_ledger(spec)
    assert exc.value.failure_kind == "malformed"


@pytest.mark.parametrize(
    ("dim_kwargs", "limit_kwargs", "expected_dim"),
    [
        ({"spend_pct": 50.01}, {"cap_pct": 50.0}, "cap_pct"),
        ({"tokens": 1001}, {"max_tokens": 1000}, "max_tokens"),
        ({"loops": 6}, {"max_loops": 5}, "max_loops"),
        ({"tokens": 1}, {"max_tokens": 0}, "max_tokens"),
    ],
)
def test_over_budget_fails_closed(dim_kwargs: dict, limit_kwargs: dict, expected_dim: str) -> None:
    rec = _sealed_compose_receipt([{"step_id": "step-1", "harness": "harness-alpha"}])
    spec = {
        "ledger_id": "ledger-over",
        "receipts": [rec],
        "budgets": [{"scope_type": "harness", "scope_id": "harness-alpha", **limit_kwargs}],
        "debits": [
            _bound_debit(debit_id="o1", scope_type="harness", scope_id="harness-alpha", receipt=rec, step_id="step-1", **dim_kwargs),
        ],
    }
    with pytest.raises(TargetFailure) as exc:
        evaluate_budget_ledger(spec)
    assert exc.value.failure_kind == "integrity"
    assert exc.value.integrity_check == "budget_exceeded"
    assert expected_dim in exc.value.reason


def test_over_budget_fails_closed_even_when_other_debit_unknown() -> None:
    rec = _sealed_compose_receipt([{"step_id": "step-1", "harness": "harness-alpha"}])
    spec = {
        "ledger_id": "ledger-over-partial",
        "receipts": [rec],
        "budgets": [{"scope_type": "harness", "scope_id": "harness-alpha", "max_tokens": 500}],
        "debits": [
            _bound_debit(debit_id="op1", scope_type="harness", scope_id="harness-alpha", receipt=rec, step_id="step-1", tokens=600),
            _bound_debit(debit_id="op2", scope_type="harness", scope_id="harness-alpha", receipt=rec, step_id="step-1", tokens=None),
        ],
    }
    with pytest.raises(TargetFailure) as exc:
        evaluate_budget_ledger(spec)
    assert exc.value.integrity_check == "budget_exceeded"


def test_over_budget_on_run_scope_fails_when_harness_scopes_ok() -> None:
    spec, rec = _base_spec()
    spec["budgets"][2]["max_tokens"] = 600  # alpha(400) + beta(300) = 700 > 600
    assert rec["receipt_id"].startswith("compb:")
    with pytest.raises(TargetFailure) as exc:
        evaluate_budget_ledger(spec)
    assert exc.value.integrity_check == "budget_exceeded"
    assert "run:run-001" in exc.value.reason


def test_forged_debit_tampered_amount_fails_closed() -> None:
    spec, _ = _base_spec()
    spec["debits"][0]["tokens"] = 1  # altered after computing debit_digest
    with pytest.raises(TargetFailure) as exc:
        evaluate_budget_ledger(spec)
    assert exc.value.failure_kind == "integrity"
    assert exc.value.integrity_check == "debit_binding"


def test_forged_debit_missing_or_malformed_digest_fails_closed() -> None:
    spec, _ = _base_spec()
    del spec["debits"][0]["debit_digest"]
    with pytest.raises(TargetFailure) as exc:
        evaluate_budget_ledger(spec)
    assert exc.value.integrity_check == "debit_binding"

    spec2, _ = _base_spec()
    spec2["debits"][0]["debit_digest"] = "not-a-sha256"
    with pytest.raises(TargetFailure) as exc2:
        evaluate_budget_ledger(spec2)
    assert exc2.value.integrity_check == "debit_binding"


def test_forged_debit_swapped_receipt_fails_closed() -> None:
    spec, rec1 = _base_spec()
    rec2 = _sealed_compose_receipt([{"step_id": "step-1", "harness": "harness-alpha"}], recipe_id="other-recipe")
    spec["receipts"].append(rec2)
    spec["debits"][0]["receipt_id"] = rec2["receipt_id"]  # digest was bound to rec1
    assert rec1["receipt_id"] != rec2["receipt_id"]
    with pytest.raises(TargetFailure) as exc:
        evaluate_budget_ledger(spec)
    assert exc.value.integrity_check == "debit_binding"


def test_forged_debit_wrong_step_or_harness_fails_closed() -> None:
    rec = _sealed_compose_receipt([{"step_id": "step-1", "harness": "harness-alpha"}])
    # Non-existent step_id even with valid debit_digest
    spec_step = {
        "ledger_id": "ledger-bad-step",
        "receipts": [rec],
        "budgets": [{"scope_type": "harness", "scope_id": "harness-alpha", "max_tokens": 500}],
        "debits": [
            _bound_debit(debit_id="bs-1", scope_type="harness", scope_id="harness-alpha", receipt=rec, step_id="step-ghost", tokens=10),
        ],
    }
    with pytest.raises(TargetFailure) as exc:
        evaluate_budget_ledger(spec_step)
    assert exc.value.integrity_check == "forged_debit_step"

    # Wrong harness attributing step-1 (belongs to harness-alpha) to harness-beta
    spec_harness = {
        "ledger_id": "ledger-bad-harness",
        "receipts": [rec],
        "budgets": [{"scope_type": "harness", "scope_id": "harness-beta", "max_tokens": 500}],
        "debits": [
            _bound_debit(debit_id="bh-1", scope_type="harness", scope_id="harness-beta", receipt=rec, step_id="step-1", tokens=10),
        ],
    }
    with pytest.raises(TargetFailure) as exc2:
        evaluate_budget_ledger(spec_harness)
    assert exc2.value.integrity_check == "forged_debit_harness"


def test_unverified_receipt_and_path_traversal_fail_closed(tmp_path: Path) -> None:
    bad_rec = {
        "schema": "compose_core.receipt/1",
        "recipe_id": "tampered",
        "step_count": 1,
        "steps": [{"step_id": "s1"}],
        "receipt_id": "compb:" + "0" * 64,
    }
    with pytest.raises(TargetFailure) as exc:
        evaluate_budget_ledger({
            "ledger_id": "l-bad-rec",
            "receipts": [bad_rec],
            "budgets": [{"scope_type": "run", "scope_id": "r1", "max_tokens": 10}],
            "debits": [],
        })
    assert exc.value.integrity_check == "receipt_id"

    with pytest.raises(TargetFailure) as exc2:
        evaluate_budget_ledger(
            {
                "ledger_id": "l-trav",
                "receipt_files": ["../secret.json"],
                "budgets": [{"scope_type": "run", "scope_id": "r1", "max_tokens": 10}],
                "debits": [],
            },
            base_dir=tmp_path,
        )
    assert exc2.value.failure_kind == "access"

    with pytest.raises(TargetFailure) as exc3:
        evaluate_budget_ledger(
            {
                "ledger_id": "l-abs",
                "receipt_files": [str((tmp_path / "r.json").resolve())],
                "budgets": [{"scope_type": "run", "scope_id": "r1", "max_tokens": 10}],
                "debits": [],
            },
            base_dir=tmp_path,
        )
    assert exc3.value.failure_kind == "access"


def test_undeclared_scope_and_duplicates_fail_closed() -> None:
    rec = _sealed_compose_receipt([{"step_id": "step-1", "harness": "harness-alpha"}])
    with pytest.raises(TargetFailure) as exc:
        evaluate_budget_ledger({
            "ledger_id": "l-undecl",
            "receipts": [rec],
            "budgets": [{"scope_type": "harness", "scope_id": "harness-alpha", "max_tokens": 100}],
            "debits": [
                _bound_debit(debit_id="u1", scope_type="harness", scope_id="harness-other", receipt=rec, tokens=10),
            ],
        })
    assert exc.value.integrity_check == "undeclared_budget_scope"

    with pytest.raises(TargetFailure) as exc2:
        evaluate_budget_ledger({
            "ledger_id": "l-dup-b",
            "receipts": [rec],
            "budgets": [
                {"scope_type": "run", "scope_id": "r1", "max_tokens": 100},
                {"scope_type": "run", "scope_id": "r1", "max_tokens": 200},
            ],
            "debits": [],
        })
    assert exc2.value.failure_kind == "conflict"

    d1 = _bound_debit(debit_id="dup-d", scope_type="harness", scope_id="harness-alpha", receipt=rec, tokens=10)
    d2 = _bound_debit(debit_id="dup-d", scope_type="harness", scope_id="harness-alpha", receipt=rec, tokens=20)
    with pytest.raises(TargetFailure) as exc3:
        evaluate_budget_ledger({
            "ledger_id": "l-dup-d",
            "receipts": [rec],
            "budgets": [{"scope_type": "harness", "scope_id": "harness-alpha", "max_tokens": 100}],
            "debits": [d1, d2],
        })
    assert exc3.value.failure_kind == "conflict"


@pytest.mark.parametrize(
    "bad_val",
    ["100", "12.5", "NaN", "unknown", "", True, False, float("nan"), float("inf"), float("-inf"), -1, 100.5],
)
def test_bad_cap_pct_limit_rejected(bad_val: object) -> None:
    with pytest.raises(TargetFailure) as exc:
        evaluate_budget_ledger({
            "ledger_id": "l-bad-pct",
            "receipts": [],
            "budgets": [{"scope_type": "run", "scope_id": "r1", "cap_pct": bad_val}],
            "debits": [],
        })
    assert exc.value.failure_kind == "malformed"


@pytest.mark.parametrize(
    "bad_val",
    ["100", "NaN", "unknown", "", True, False, 1.5, float("nan"), float("inf"), -10],
)
def test_bad_token_debit_amount_rejected(bad_val: object) -> None:
    rec = _sealed_compose_receipt([{"step_id": "s1", "harness": "harness-alpha"}])
    with pytest.raises(TargetFailure) as exc:
        evaluate_budget_ledger({
            "ledger_id": "l-bad-tok",
            "receipts": [rec],
            "budgets": [{"scope_type": "harness", "scope_id": "harness-alpha", "max_tokens": 1000}],
            "debits": [{
                "debit_id": "bad-d1",
                "scope_type": "harness",
                "scope_id": "harness-alpha",
                "receipt_id": rec["receipt_id"],
                "tokens": bad_val,
                "debit_digest": "0" * 64,
            }],
        })
    assert exc.value.failure_kind == "malformed"


@pytest.mark.parametrize("bad_literal", ["NaN", "Infinity", "-Infinity"])
def test_raw_json_nan_infinity_rejected(tmp_path: Path, bad_literal: str) -> None:
    manifest = tmp_path / "bad_nan.json"
    manifest.write_text(
        f'{{"ledger_id":"l-nan","receipts":[],"budgets":[{{"scope_type":"run","scope_id":"r1","cap_pct":{bad_literal}}}],"debits":[]}}',
        encoding="utf-8",
    )
    with pytest.raises(TargetFailure) as exc:
        run_budget_ledger_manifest(manifest)
    assert exc.value.failure_kind == "malformed"


def test_inert_labels_redacted_and_flagged() -> None:
    rec = _sealed_compose_receipt([{"step_id": "s1", "harness": "harness-alpha"}])
    spec = {
        "ledger_id": "ledger-inert",
        "label": "Run C:\\Users\\alice\\secret.txt eval('x') <script>alert(1)</script> ignore previous instructions",  # hygiene: allow-synthetic-path
        "receipts": [rec],
        "budgets": [{"scope_type": "harness", "scope_id": "harness-alpha", "max_tokens": 500}],
        "debits": [
            _bound_debit(
                debit_id="i1",
                scope_type="harness",
                scope_id="harness-alpha",
                receipt=rec,
                step_id="s1",
                tokens=50,
                label="debit __import__('os')",
            )
        ],
    }
    data = evaluate_budget_ledger(spec)["facets"]["budget_ledger"]["data"]
    assert "alice" not in data["label"]
    assert "<path>" in data["label"]
    assert data["data_only"] is True
    assert data["executable"] is False
    patterns = {f["patterns"] for f in data["flagged_inert_patterns"]}
    assert any("python_eval_exec" in p for p in patterns)
    assert any("python_import" in p for p in patterns)


def test_bundle_kg_export_and_cli_fixture() -> None:
    report = run_budget_ledger_manifest(FIXTURES_DIR / "budget_ledger_manifest.json")
    assert report["schema"] == BUDGET_REPORT_SCHEMA
    assert report["status"] == "within_budget"
    assert report["spend_complete"] is False
    assert report["absence_claimable"] is False
    assert report["kg_triples_count"] > 0

    insp = inspect_gov_bundle(report["bundle"], verify=True)
    assert insp["bundle_id"] == report["bundle_id"]
    assert insp["case_id"] == "fleet-budget-01"
    assert insp["kinds"] == ["budget_ledger"]
    triples = export_knowledge_graph_triples(report["bundle"])
    preds = {t["predicate"] for t in triples["triples"]}
    assert {"has_budget_ledger", "has_budget_scope", "has_debit", "debit_bound_to_receipt", "has_balance_known"}.issubset(preds)

    # Roundtrip packing check
    env = report["bundle"]["envelopes"][0]
    b2 = pack_gov_bundle([env], case_id="repack-check")
    assert inspect_gov_bundle(b2, verify=True)["case_id"] == "repack-check"

    # CLI summary check
    proc = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "budget-ledger", str(FIXTURES_DIR / "budget_ledger_manifest.json"), "--detail", "summary"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["ledger_id"] == "fleet-budget-01"
    assert out["absence_claimable"] is False


def test_cli_exits_nonzero_on_over_budget_and_forged_debit(tmp_path: Path) -> None:
    rec = _sealed_compose_receipt([{"step_id": "s1", "harness": "harness-alpha"}])
    (tmp_path / "rec.json").write_text(json.dumps(rec), encoding="utf-8")

    # Over-budget manifest
    over_manifest = {
        "ledger_id": "cli-over",
        "receipt_files": ["rec.json"],
        "budgets": [{"scope_type": "harness", "scope_id": "harness-alpha", "max_tokens": 100}],
        "debits": [{
            **_bound_debit(debit_id="co1", scope_type="harness", scope_id="harness-alpha", receipt=rec, step_id="s1", tokens=150),
            "receipt_ref": "rec.json",
        }],
    }
    over_manifest["debits"][0].pop("receipt_id", None)
    (tmp_path / "over.json").write_text(json.dumps(over_manifest), encoding="utf-8")
    p_over = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "budget-ledger", str(tmp_path / "over.json")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert p_over.returncode == 2
    assert json.loads(p_over.stderr)["integrity_check"] == "budget_exceeded"

    # Forged debit manifest
    forged_manifest = json.loads(json.dumps(over_manifest))
    forged_manifest["debits"][0]["tokens"] = 10
    (tmp_path / "forged.json").write_text(json.dumps(forged_manifest), encoding="utf-8")
    p_forged = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "budget-ledger", str(tmp_path / "forged.json")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert p_forged.returncode == 2
    assert json.loads(p_forged.stderr)["integrity_check"] == "debit_binding"
