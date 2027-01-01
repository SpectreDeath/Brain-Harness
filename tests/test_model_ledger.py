"""Item 4 tests: acceptance ledger, actual-model attribution, human verdicts, promotion math, checker export."""

from __future__ import annotations

import copy
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import threading
import urllib.error
import urllib.request

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
for p in (REPO_ROOT, REPO_ROOT / "harness-portal-hub" / "_tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from _compose import model_chat as mc, model_ledger as ml, model_registry as mr  # noqa: E402
from _compose.dashboard import create_dashboard_server  # noqa: E402
from _compose.io_guard import ComposeFailure  # noqa: E402
from _compose.model_http import HttpRequest, HttpResult  # noqa: E402
from portal_core import evaluate_model_gateway  # noqa: E402

NOW = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def _inproc_runner(manifest: dict) -> dict:
    env = evaluate_model_gateway(copy.deepcopy(manifest))
    return {"decisions": env["facets"]["model_gateway"]["data"]["decisions"]}


def _sample_run(run_id: str = "run-1", **over) -> dict:
    r = {
        "run_id": run_id,
        "request_id": f"req-{run_id}",
        "date": "2027-01-01",
        "task_id": "t-1",
        "task_class": "execute",
        "data_class": "general",
        "picked_endpoint": "openrouter-free",
        "chosen_endpoint": "openrouter-free",
        "called_endpoint": "openrouter-free",
        "requested_model": "openrouter/free",
        "actual_model": "google/gemma-4-31b-it:free",
        "actual_model_source": "response",
        "decision_id": f"chat-{run_id}",
        "decision_seal": "mgrd:" + "a" * 64,
        "decision_expires_at_utc": "2027-01-01T12:10:00Z",
        "outcome": "completed",
        "refusal_code": None,
        "prompt_tokens": 12,
        "output_tokens": 8,
        "wall_clock_s": 1.25,
        "context_limit": 32768,
        "tool_calls_valid": 0,
        "tool_calls_total": 0,
        "attempts": [{"n": 1, "code": "ok"}],
        "fallback_used": False,
    }
    r.update(over)
    return r


def _http_req(url: str, *, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


# ---------------------------------------------------------------- schema & path confinement


def test_default_path_is_generic_and_no_laptop_path_hardcoded() -> None:
    src = (REPO_ROOT / "_compose" / "model_ledger.py").read_text(encoding="utf-8")
    assert "D:\\local-models" not in src and "local-models" not in src
    p = ml.resolve_ledger_path(REPO_ROOT, env={})
    assert p.name == "ledger.csv" and ".compose_state" in p.parts


@pytest.mark.parametrize("bad_path", [
    "../escape/ledger.csv",
    "a/../../escape.csv",
    "C:/Users/x/Brain Harness/ledger.csv",
    "   ",
])
def test_path_traversal_and_brain_harness_refused(tmp_path: Path, bad_path: str) -> None:
    with pytest.raises(ComposeFailure):
        ml.resolve_ledger_path(tmp_path, ledger_path=bad_path, env={})
    led = ml.ModelChatLedger(tmp_path, ledger_path=bad_path, env={})
    assert led.read_all()["status"] == "failed"
    with pytest.raises(ComposeFailure):
        led.record(_sample_run())


def test_15_column_existing_csv_migrates_header_preserving_rows(tmp_path: Path) -> None:
    csv_path = tmp_path / "ledger.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(ml.BASE_COLUMNS))
        w.writeheader()
        w.writerow({"date": "2026-12-30", "task_id": "old-1", "model": "qwen3-coder-30b-a3b", "pass": "false", "fail_reason": "corrupt_diff"})

    led = ml.ModelChatLedger(tmp_path, ledger_path=csv_path)
    res = led.record(_sample_run("run-new"))
    assert res["status"] == "recorded" and res["header_migrated"] is True and res["row_count"] == 2
    data = led.read_all()
    assert tuple(data["columns"]) == ml.ALL_COLUMNS
    assert data["rows"][0]["task_id"] == "old-1" and data["rows"][0]["pass"] == "false"
    assert data["rows"][1]["run_id"] == "run-new" and data["rows"][1]["pass"] == ""


def test_directory_as_ledger_path_is_named_failure_not_complete(tmp_path: Path) -> None:
    d = tmp_path / "not_a_file"
    d.mkdir()
    led = ml.ModelChatLedger(tmp_path, ledger_path=d)
    assert led.read_all()["status"] == "failed"
    with pytest.raises(ComposeFailure):
        led.record(_sample_run())


def test_malformed_ledger_missing_base_columns_refused(tmp_path: Path) -> None:
    p = tmp_path / "bad.csv"
    p.write_text("col_a,col_b\n1,2\n", encoding="utf-8")
    led = ml.ModelChatLedger(tmp_path, ledger_path=p)
    assert led.read_all()["status"] == "failed"


# ---------------------------------------------------------------- actual model & idempotency


def test_actual_model_recorded_and_absence_never_substituted(tmp_path: Path) -> None:
    led = ml.ModelChatLedger(tmp_path, ledger_path=tmp_path / "ledger.csv")
    led.record(_sample_run("r-actual", requested_model="openrouter/free", actual_model="z-ai/glm-5.3:free", actual_model_source="response"))
    led.record(_sample_run("r-absent", requested_model="openrouter/free", actual_model=None, actual_model_source="absent"))
    led.record(_sample_run("r-mismatch-src", requested_model="openrouter/free", actual_model="openrouter/free", actual_model_source="absent"))

    rows = {r["run_id"]: r for r in led.read_all()["rows"]}
    assert rows["r-actual"]["model"] == "z-ai/glm-5.3:free" and rows["r-actual"]["requested_model"] == "openrouter/free"
    assert rows["r-absent"]["model"] == "" and rows["r-absent"]["actual_model_source"] == "absent"
    assert rows["r-mismatch-src"]["model"] == "" and rows["r-mismatch-src"]["actual_model_source"] == "absent"


def test_duplicate_record_does_not_double_row(tmp_path: Path) -> None:
    led = ml.ModelChatLedger(tmp_path, ledger_path=tmp_path / "ledger.csv")
    a = led.record(_sample_run("r-dup"))
    b = led.record(_sample_run("r-dup"))
    c = led.record(_sample_run("r-dup-2", request_id="req-r-dup"))
    assert a["duplicate"] is False and b["duplicate"] is True and c["duplicate"] is True
    assert led.read_all()["row_count"] == 1


def test_refusal_and_rate_limit_rows_are_recorded_without_prompt_bodies(tmp_path: Path) -> None:
    led = ml.ModelChatLedger(tmp_path, ledger_path=tmp_path / "ledger.csv")
    led.record(_sample_run("r-ref", outcome="refused", refusal_code="investigation_material_external_refused", actual_model=None, actual_model_source="absent"))
    led.record(_sample_run("r-429", outcome="rate_limited", refusal_code="rate_limited", retry_after_s=15))
    raw_text = (tmp_path / "ledger.csv").read_text(encoding="utf-8")
    assert "investigation_material_external_refused" in raw_text and "rate_limited" in raw_text
    assert led.read_all()["row_count"] == 2


# ---------------------------------------------------------------- human verdicts & promotion math


def test_verdict_strict_bool_and_promotion_denominator(tmp_path: Path) -> None:
    led = ml.ModelChatLedger(tmp_path, ledger_path=tmp_path / "ledger.csv")
    for i in range(10):
        led.record(_sample_run(f"e-{i}", task_class="execute"))
    # Unmarked runs stay unmarked, never auto-pass
    p0 = led.read_all()["promotion"]
    assert p0["overall"]["marked_count"] == 0 and p0["overall"]["pass_count"] == 0 and p0["overall"]["eligible"] is False

    for bad in ("true", "false", 1, 0, None):
        with pytest.raises(ComposeFailure):
            led.set_verdict(run_id="e-0", passed=bad)

    for i in range(8):
        led.set_verdict(run_id=f"e-{i}", passed=True, reviewer="alice")
    for i in range(8, 10):
        led.set_verdict(run_id=f"e-{i}", passed=False, reviewer="alice", fail_reason="bad_output")

    p1 = led.read_all()["promotion"]
    ex = p1["by_class"]["execute"]
    assert ex["marked_count"] == 10 and ex["pass_count"] == 8 and ex["pass_rate"] == 0.8 and ex["eligible"] is True
    assert "execute" in p1["eligible_classes"]


def test_checker_class_fail_open_blocks_promotion(tmp_path: Path) -> None:
    led = ml.ModelChatLedger(tmp_path, ledger_path=tmp_path / "ledger.csv")
    for i in range(9):
        led.record(_sample_run(f"c-{i}", task_class="check", outcome="completed"))
        led.set_verdict(run_id=f"c-{i}", passed=True, reviewer="checker")
    # 10th checker row was refused yet marked pass=true -> fail-open!
    led.record(_sample_run("c-9", task_class="check", outcome="refused", refusal_code="gateway_refused"))
    led.set_verdict(run_id="c-9", passed=True, reviewer="bad-mark")

    p = led.read_all()["promotion"]
    chk = p["by_class"]["check"]
    assert chk["pass_rate"] == 1.0 and chk["fail_open_count"] == 1 and chk["eligible"] is False
    assert p["overall"]["eligible"] is False


# ---------------------------------------------------------------- checker export & live HTTP integration


def test_checker_export_and_dashboard_ledger_endpoints(tmp_path: Path) -> None:
    led = ml.ModelChatLedger(tmp_path, ledger_path=tmp_path / "ledger.csv")

    def provider(req: HttpRequest) -> HttpResult:
        if req.url.endswith("/health"):
            return HttpResult(status=200, body=b"{}")
        if req.url.endswith("/models"):
            return HttpResult(status=200, body=json.dumps({"data": [{"id": "qwen3-coder-30b-a3b"}]}).encode("utf-8"))
        if req.url.endswith("/chat/completions"):
            return HttpResult(
                status=200,
                body=json.dumps({
                    "model": "qwen3-coder-30b-a3b-Q4_K_M",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": "secret prompt echo"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 9, "completion_tokens": 4},
                }).encode("utf-8"),
                elapsed_s=0.3,
            )
        return HttpResult(error="transport_error")

    svc = mc.ModelChatService(
        tmp_path,
        permission_rules=[{"decision": "allow", "tool": "model_send"}],
        registry=mr.load_registry_manifest(mr.SEED_MANIFEST),
        transport=provider,
        gateway_runner=_inproc_runner,
        recorder=led,
        clock=lambda: NOW,
        env={},
    )
    srv = create_dashboard_server(REPO_ROOT, host="127.0.0.1", port=0, model_chat_service=svc, model_chat_ledger=led)
    host, port = srv.server_address[:2]
    base = f"http://{host}:{port}"
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        code, sent = _http_req(
            base + "/api/model-chat/send",
            method="POST",
            body={"request_id": "led-1", "task_class": "execute", "data_class": "general", "prompt": "MY_SECRET_PROMPT_BODY", "endpoint": "local-qwen-coder"},
        )
        assert code == 200 and sent["run"]["run_complete"] is True
        run_id = sent["run"]["run_id"]

        code, ledger_view = _http_req(base + "/api/model-chat/ledger")
        assert code == 200 and ledger_view["row_count"] == 1
        assert "MY_SECRET_PROMPT_BODY" not in json.dumps(ledger_view)
        assert "secret prompt echo" not in json.dumps(ledger_view)

        # Bad string-bool verdict rejected
        code, _ = _http_req(base + "/api/model-chat/verdict", method="POST", body={"run_id": run_id, "pass": "true"})
        assert code == 400

        # Valid human verdict updates promotion display with denominator
        code, v_out = _http_req(base + "/api/model-chat/verdict", method="POST", body={"run_id": run_id, "pass": True, "reviewer": "alice"})
        assert code == 200 and v_out["promotion"]["overall"]["pass_count"] == 1 and v_out["promotion"]["overall"]["marked_count"] == 1

        # Checker export carries underlying record with seal and actual model
        code, exp = _http_req(base + "/api/model-chat/export-checker")
        assert code == 200 and exp["schema"] == ml.CHECKER_EXPORT_SCHEMA and exp["record_count"] == 1
        rec = exp["records"][0]
        assert rec["run_id"] == run_id and rec["actual_model"] == "qwen3-coder-30b-a3b-Q4_K_M"
        assert rec["decision_seal"].startswith("mgrd:") and rec["pass"] == "true" and rec["verdict_by"] == "alice"
    finally:
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------- Item 3 fix: CSV formula injection


@pytest.mark.parametrize("payload", [
    "=2+5+cmd|calc",
    "+SUM(A1:A2)",
    "-1+1",
    "@SUM(1+1)",
    "|calc",
    "%COMSPEC%",
    "  =1+1",
    "\t=1+1",
    "\r=1+1",
    " \t+1+1",
    "  @cmd",
    "\tplain_leading_tab",
    "\rplain_leading_cr",
])
def test_csv_formula_injection_neutralized_on_write(tmp_path: Path, payload: str) -> None:
    led = ml.ModelChatLedger(tmp_path, ledger_path=tmp_path / "ledger.csv")
    led.record(_sample_run(
        "f-1",
        actual_model=payload,
        actual_model_source="response",
        requested_model=payload,
        task_id=payload,
        refusal_code=payload,
    ))
    led.set_verdict(run_id="f-1", passed=False, reviewer=payload, fail_reason=payload)
    row = led.read_all()["rows"][0]
    for col in ("model", "requested_model", "task_id", "refusal_code", "verdict_by", "fail_reason"):
        assert row[col] == "'" + payload, (col, row[col])


@pytest.mark.parametrize("benign", [
    "",
    "qwen3-coder-30b-a3b-Q4_K_M",
    "google/gemma-4-31b-it:free",
    "z-ai/glm-5.3:free",
    "openrouter/free",
    "alice",
    "bench-smoke-1",
    "12.5",
    "'=already-escaped",
])
def test_benign_csv_values_unchanged(benign: str) -> None:
    assert ml.sanitize_csv_cell(benign) == benign


def test_existing_ledger_rows_not_silently_rewritten(tmp_path: Path) -> None:
    csv_path = tmp_path / "ledger.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(ml.BASE_COLUMNS))
        w.writeheader()
        w.writerow({"date": "2026-12-30", "task_id": "old-raw", "model": "=legacy_raw", "pass": "false"})

    led = ml.ModelChatLedger(tmp_path, ledger_path=csv_path)
    assert led.read_all()["rows"][0]["model"] == "=legacy_raw"
    led.record(_sample_run("new-safe", actual_model="=2+5+cmd|calc", actual_model_source="response"))
    rows = led.read_all()["rows"]
    assert rows[0]["model"] == "=legacy_raw"
    assert rows[1]["model"] == "'=2+5+cmd|calc"


# ---------------------------------------------------------------- Item 0.3: task-class case escape


@pytest.mark.parametrize("tc", ["Check", "CHECK", " check ", "ChEcK"])
def test_promotion_task_class_case_escape_fails_closed(tc: str) -> None:
    rows = [
        {"task_class": tc, "pass": "true", "outcome": "completed"}
        for _ in range(9)
    ] + [
        {"task_class": tc, "pass": "true", "outcome": "refused"}
    ]
    promo = ml.compute_promotion(rows)
    assert "check" in promo["by_class"]
    assert tc not in promo["by_class"]
    cls = promo["by_class"]["check"]
    assert cls["marked_count"] == 10
    assert cls["fail_open_count"] == 1
    assert cls["eligible"] is False
    assert "check" not in promo["eligible_classes"]
    assert promo["overall"]["fail_open_count"] == 1
    assert promo["overall"]["eligible"] is False


def test_promotion_lowercase_service_rows_unchanged() -> None:
    rows = [{"task_class": "execute", "pass": "true", "outcome": "completed"} for _ in range(10)]
    promo = ml.compute_promotion(rows)
    assert promo["by_class"]["execute"]["eligible"] is True
    assert promo["eligible_classes"] == ["execute"]
    assert promo["overall"]["eligible"] is True


# ---------------------------------------------------------------- Kilo #2 Item 0.3: paid actual-model demotion


def test_paid_actual_model_on_free_endpoint_demotes_and_excludes_from_promotion(tmp_path: Path) -> None:
    rows = [
        {
            "task_class": "execute",
            "pass": "true",
            "outcome": "completed",
            "called_endpoint": "kilo-auto-free",
            "actual_model_source": "response",
            "free_lane_verified": "true",
            "free_lane_mismatch": "",
        }
        for _ in range(9)
    ] + [
        {
            "task_class": "execute",
            "pass": "true",
            "outcome": "demoted_paid_model",
            "called_endpoint": "kilo-auto-free",
            "actual_model_source": "response",
            "free_lane_verified": "false",
            "free_lane_mismatch": "actual_not_in_free_roster:kilo-auto-free:paid/model-x",
        }
    ]
    promo = ml.compute_promotion(rows)
    assert promo["by_class"]["execute"]["free_lane_demoted_count"] == 1
    assert promo["by_class"]["execute"]["pass_count"] == 9
    assert promo["overall"]["fail_open_count"] == 1
    assert promo["overall"]["eligible"] is False
    # Absent actual model on free lane also never counts as verified free pass
    absent_row = {
        "task_class": "execute",
        "pass": "true",
        "outcome": "completed",
        "called_endpoint": "kilo-auto-free",
        "actual_model_source": "absent",
        "free_lane_verified": "false",
        "free_lane_mismatch": "actual_model_absent:kilo-auto-free",
    }
    promo2 = ml.compute_promotion([absent_row])
    assert promo2["by_class"]["execute"]["pass_count"] == 0
    assert promo2["by_class"]["execute"]["free_lane_demoted_count"] == 1
