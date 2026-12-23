"""HTTP integration tests for the pure-stdlib browser UI testing dashboard."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import threading
import urllib.error
import urllib.request

from click.testing import CliRunner

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from _compose import compose_cli  # noqa: E402
from _compose.approval_store import ApprovalStore  # noqa: E402
from _compose.dashboard import create_dashboard_server  # noqa: E402
from _compose.io_guard import ComposeFailure  # noqa: E402


def _http_json(url: str, *, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_dashboard_loopback_enforcement_and_live_http_endpoints(tmp_path: Path) -> None:
    # 1. Security guard: refuse non-loopback binds
    try:
        create_dashboard_server(REPO_ROOT, host="0.0.0.0", port=0)
        raise AssertionError("Expected ComposeFailure refusing 0.0.0.0 bind")
    except ComposeFailure as exc:
        assert exc.failure_kind == "access"

    # 2. Spin up real loopback server on ephemeral port (0)
    srv = create_dashboard_server(REPO_ROOT, host="127.0.0.1", port=0)
    host, port = srv.server_address[:2]
    base = f"http://{host}:{port}"
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    try:
        # GET / renders offline HTML UI with all 5 tabs & JS hooks
        with urllib.request.urlopen(base + "/", timeout=10) as html_resp:
            assert html_resp.status == 200
            html_body = html_resp.read().decode("utf-8")
            assert "Testing &amp; Ontological Decision Lab" in html_body
            assert "/api/benchmark" in html_body and "/api/experiment" in html_body
            assert "studio-dag-svg" in html_body and "/api/studio/synthesize-run" in html_body
            assert "recipe-health-summary" in html_body
            assert "tab-stylometry" in html_body and "/api/stylometry/analyze" in html_body

        # GET /api/overview
        code, overview = _http_json(base + "/api/overview")
        assert code == 200
        assert overview["harness_count"] == 29
        assert overview["card_parity_count"] == 29
        assert overview["triple_count"] >= 500

        # GET /api/harness/harness-osint & /api/memory
        code, h_info = _http_json(base + "/api/harness/harness-osint")
        assert code == 200 and h_info["microkernel"]["harness"] == "harness-osint"
        assert "SKILL: harness-osint" in h_info["card_markdown"]

        code, mem = _http_json(base + "/api/memory")
        assert code == 200 and mem["episode_count"] >= 8

        # POST /api/tests/integrity
        code, integ = _http_json(base + "/api/tests/integrity", method="POST", body={})
        assert code == 200
        assert integ["microkernel_count"] == 29
        assert integ["landscape_fresh"] is True

        # POST /api/benchmark with custom scenario pack + ablation check
        custom_pack = {
            "schema": "compose_core.benchmark_scenarios/1",
            "scenarios": [
                {
                    "id": "ui_probe_1",
                    "category": "boundary_trap",
                    "query": "use osint recon tools to disassemble firmware and inspect ELF binary",
                    "expected_harnesses": ["harness-reverse-engineering"],
                    "forbidden_harnesses": ["harness-osint"],
                    "top_k": 2,
                }
            ],
        }
        code, bench = _http_json(
            base + "/api/benchmark",
            method="POST",
            body={"custom_scenarios": custom_pack, "strategies": ["md_grep", "onto_graph_memory"]},
        )
        assert code == 200
        assert bench["scorecard"]["onto_graph_memory"]["out_of_scope_violation_rate"] == 0.0

        # POST /api/experiment with live recipe execution
        code, exp = _http_json(
            base + "/api/experiment",
            method="POST",
            body={"query": "run osint recon exif gps geojson export into geospatial gis crs check", "execute": True},
        )
        assert code == 200
        assert exp["execution_receipt"]["verified"] is True
        assert exp["execution_receipt"]["receipt_id"].startswith("compb:")

        # POST /api/tests/run executing one fast unit test file live via subprocess
        code, trun = _http_json(base + "/api/tests/run", method="POST", body={"target": "benchmark_gate"})
        assert code == 200
        assert trun["passed"] is True

        # Track C + Governance routes: /api/recipes, /api/recipes/audit, /api/triage
        code, rec_cat = _http_json(base + "/api/recipes")
        assert code == 200 and rec_cat["recipe_count"] >= 13
        assert rec_cat["counts_by_freshness"]["BROKEN"] == 0

        code, rec_audit = _http_json(base + "/api/recipes/audit")
        assert code == 200 and rec_audit["recipe_count"] >= 13 and rec_audit["counts_by_freshness"]["BROKEN"] == 0

        code, tri = _http_json(
            base + "/api/triage",
            method="POST",
            body={"query": "reconcile Acme failed payments across stripe postgres and gdrive contract before refund"},
        )
        assert code == 200 and tri["recommendation"] == "ONTOLOGY_RECIPE_RECOMMENDED"
        assert tri["checks"]["cross_app_entity_resolution"] is True
        assert tri["checks"]["consequential_agent_action"] is True

        code, studio = _http_json(base + "/api/recipes/run", method="POST", body={"recipe_id": "peer_to_peer_typed_mesh"})
        assert code == 200 and studio["receipt_id"].startswith("compb:") and studio["step_count"] == 8

        code, app_q = _http_json(base + "/api/approvals")
        assert code == 200 and app_q["pending_count"] >= 1
        pending_call = app_q["pending"][0]["call"]

        code, approved = _http_json(base + "/api/approvals/decide", method="POST", body={"call": pending_call, "approved": True, "reviewer": "ops-lead"})
        assert code == 200 and approved["decision"] == "ALLOW_APPROVED" and approved["action_audit_id"].startswith("act:")

        # Re-deciding an already-resolved call must fail closed (400 conflict)
        try:
            _http_json(base + "/api/approvals/decide", method="POST", body={"call": pending_call, "approved": False, "reviewer": "ops-lead"})
            raise AssertionError("Expected HTTP 400 rejecting duplicate/conflicting decision")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400

        # Submit a second distinct call (even with spoofed human_approved=True) -> stripped to REQUIRE_HUMAN_APPROVAL, then deny
        second_call = {
            "action_id": "issue_refund",
            "params": {"stripe_sub_id": "sub_acme_100", "amount_usd": 750},
            "caller": "renewal-triage-agent",
            "caller_permissions": ["billing:refund"],
            "human_approved": True,
            "evidence_refs": ["ev:acme_billing"],
        }
        code, sub2 = _http_json(base + "/api/approvals/submit", method="POST", body={"call": second_call})
        assert code == 200 and sub2["entry"]["decision"] == "REQUIRE_HUMAN_APPROVAL"
        code, denied = _http_json(base + "/api/approvals/decide", method="POST", body={"call": second_call, "approved": False, "reviewer": "ops-lead"})
        assert code == 200 and denied["decision"] == "DENY" and denied["action_audit_id"].startswith("act:")

        # CSRF guard rejects text/plain POSTs without application/json
        csrf_req = urllib.request.Request(
            base + "/api/memory/record",
            data=json.dumps({"query": "csrf", "harness_chain": ["harness-osint"]}).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "text/plain"},
        )
        try:
            urllib.request.urlopen(csrf_req, timeout=10)
            raise AssertionError("Expected HTTP 415 rejecting non-JSON Content-Type")
        except urllib.error.HTTPError as exc:
            assert exc.code in (400, 415)

        # POST /api/studio/synthesize-run with live execution & SVG DAG payload
        code, synth = _http_json(
            base + "/api/studio/synthesize-run",
            method="POST",
            body={
                "query": "ingest customer records from portal hub, fuse into knowledge graph, and validate SHACL ontology",
                "execute": True,
                "record_memory": False,
            },
        )
        assert code == 200 and synth["executed"] is True
        assert synth["execution"]["verification"]["verified"] is True
        assert synth["dag"]["nodes"] and all(n["status"] == "ok" for n in synth["dag"]["nodes"])
        assert isinstance(synth["similar_recipes"], list)

        # POST /api/stylometry/analyze (fixtures + inline modes)
        code, st_fix = _http_json(base + "/api/stylometry/analyze", method="POST", body={"mode": "fixtures"})
        assert code == 200 and st_fix["schema"] == "compose_core.stylometry_lab/1"
        assert st_fix["bundle_id"].startswith("stylob:")
        assert st_fix["compare_authors"]["top_candidate"] == "author_mercer"
        assert st_fix["watermarks"]["invisible_marker_count"] == 2
        assert st_fix["rolling_delta"]["window_count"] >= 1

        code, st_inl = _http_json(
            base + "/api/stylometry/analyze",
            method="POST",
            body={
                "mode": "inline",
                "text": "To be perfectly honest, the audit was completed.\u200b Needless to say, the audit was not started yet.",
                "candidates": {
                    "author_a": "The municipal ledger had been inspected prior to the winter audit.",
                    "author_b": "Quick update from the harbor desk today.",
                },
            },
        )
        assert code == 200 and st_inl["watermarks"]["invisible_marker_count"] == 1
        assert st_inl["rhetoric_logic"]["contradiction_count"] >= 1
        assert st_inl["compare_authors"]["top_candidate"] in {"author_a", "author_b"}

        # 404 on unknown route returns clean JSON
        try:
            _http_json(base + "/api/does-not-exist")
            raise AssertionError("Expected HTTPError 404")
        except urllib.error.HTTPError as err:
            assert err.code == 404
    finally:
        srv.shutdown()
        srv.server_close()

    # Check CLI help & workspace memory record against isolated tmp_path server
    runner = CliRunner()
    res = runner.invoke(compose_cli.cli, ["dashboard", "--help"])
    assert res.exit_code == 0 and "--no-open" in res.output

    # Verify /api/memory/record on isolated tmp_path workspace
    iso_ws = tmp_path / "ws"
    (iso_ws / "cards").mkdir(parents=True)
    iso_srv = create_dashboard_server(iso_ws, host="127.0.0.1", port=0)
    ih, ip = iso_srv.server_address[:2]
    ithread = threading.Thread(target=iso_srv.serve_forever, daemon=True)
    ithread.start()
    try:
        code, rec = _http_json(
            f"http://{ih}:{ip}/api/memory/record",
            method="POST",
            body={"query": "ui test ep", "harness_chain": ["harness-osint", "harness-geospatial-gis"], "outcome": "ok"},
        )
        assert code == 200 and rec["episode_count"] == 1
    finally:
        iso_srv.shutdown()
        iso_srv.server_close()

    # Verify persistent ApprovalStore across server restarts (/api/approvals/submit + /api/approvals/decide)
    store_file = tmp_path / "approval_inbox.json"
    srv1 = create_dashboard_server(REPO_ROOT, host="127.0.0.1", port=0, approval_store_path=store_file)
    h1, p1 = srv1.server_address[:2]
    t1 = threading.Thread(target=srv1.serve_forever, daemon=True)
    t1.start()
    submitted_call = {
        "action_id": "issue_refund",
        "params": {"stripe_sub_id": "sub_acme_999", "amount_usd": 650},
        "caller": "billing-agent",
        "caller_permissions": ["billing:refund"],
        "human_approved": False,
        "evidence_refs": ["ev:acme_billing"],
    }
    try:
        code, sub = _http_json(f"http://{h1}:{p1}/api/approvals/submit", method="POST", body={"call": submitted_call})
        assert code == 200 and sub["persisted"] is True
        assert sub["entry"]["decision"] == "REQUIRE_HUMAN_APPROVAL"
        code, dec = _http_json(
            f"http://{h1}:{p1}/api/approvals/decide",
            method="POST",
            body={"call": submitted_call, "approved": True, "reviewer": "release-lead"},
        )
        assert code == 200 and dec["persisted"] is True and dec["decision"] == "ALLOW_APPROVED"
    finally:
        srv1.shutdown()
        srv1.server_close()

    srv2 = create_dashboard_server(REPO_ROOT, host="127.0.0.1", port=0, approval_store_path=store_file)
    h2, p2 = srv2.server_address[:2]
    t2 = threading.Thread(target=srv2.serve_forever, daemon=True)
    t2.start()
    try:
        code, state2 = _http_json(f"http://{h2}:{p2}/api/approvals")
        assert code == 200 and state2["persisted"] is True and state2["decision_count"] == 1
        assert state2["decisions"][0]["reviewer"] == "release-lead"
        assert not any(
            item["call"].get("params", {}).get("stripe_sub_id") == "sub_acme_999"
            for item in state2["pending"]
        )
    finally:
        srv2.shutdown()
        srv2.server_close()


def test_approval_store_separation_of_duties_and_dissent(tmp_path: Path) -> None:
    store = ApprovalStore(REPO_ROOT, tmp_path / "sep_inbox.json")
    call = {"action_id": "issue_refund", "caller": "billing-agent", "params": {"amount_usd": 500}}

    # Self-approval blocked
    try:
        store.record_decision(call, {"approved": True, "reviewer": "billing-agent", "decision": "ALLOW_APPROVED"})
        raise AssertionError("Expected ComposeFailure blocking self-approval")
    except ComposeFailure as exc:
        assert exc.failure_kind == "access"

    # Risk reviewer cannot overlap with authorizer/caller, nor approve on do-not-proceed
    try:
        store.record_decision(call, {"approved": True, "reviewer": "lead", "risk_reviewer": "lead", "decision": "ALLOW_APPROVED"})
        raise AssertionError("Expected ComposeFailure blocking overlapping risk_reviewer")
    except ComposeFailure as exc:
        assert exc.failure_kind == "access"

    try:
        store.record_decision(
            call,
            {"approved": True, "reviewer": "lead", "risk_reviewer": "auditor", "risk_recommendation": "do-not-proceed", "decision": "ALLOW_APPROVED"},
        )
        raise AssertionError("Expected ComposeFailure blocking do-not-proceed approval")
    except ComposeFailure as exc:
        assert exc.failure_kind == "access"

    # Valid 3-party decision and dissent preservation on denial
    ok_rec = store.record_decision(
        call,
        {"approved": True, "reviewer": "lead", "risk_reviewer": "auditor", "risk_recommendation": "proceed", "decision": "ALLOW_APPROVED"},
    )
    assert ok_rec["risk_reviewer"] == "auditor"
    deny_rec = store.record_decision(call, {"approved": False, "reviewer": "lead", "decision": "DENY", "dissent": "Missing receipt"})
    assert deny_rec["dissent"] == "Missing receipt"


def test_approval_store_injected_evaluator_avoids_subprocess_spawns(tmp_path: Path) -> None:
    calls_seen: list[str] = []

    def _fake_evaluator(ws_root: Path, action_call: dict, catalog_path: Path) -> dict:
        del ws_root, catalog_path
        calls_seen.append(str(action_call.get("action_id") or ""))
        approved = bool(action_call.get("human_approved", False))
        decision = "ALLOW_APPROVED" if approved else "REQUIRE_HUMAN_APPROVAL"
        return {
            "evidence_id": "ev:fake_eval",
            "facets": {
                "kinetic_action": {
                    "data": {
                        "decision": decision,
                        "action_audit_id": "act:fake_audit",
                    }
                }
            },
        }

    store = ApprovalStore(REPO_ROOT, tmp_path / "fake_eval_inbox.json", evaluator=_fake_evaluator)
    q1 = store.load_queue()
    fixture_eval_count = len(calls_seen)
    assert fixture_eval_count >= 1
    assert q1["pending_count"] >= 1

    # Second load_queue uses cached fixture evaluations unless force_refresh=True
    store.load_queue()
    assert len(calls_seen) == fixture_eval_count

    # submit_call only evaluates the submitted call once (no redundant fixture re-evaluation)
    sub = store.submit_call({"action_id": "issue_refund", "caller": "agent-x", "params": {"amount": 500}})
    assert len(calls_seen) == fixture_eval_count + 1
    assert sub["entry"]["decision"] == "REQUIRE_HUMAN_APPROVAL"
    assert sub["pending_count"] >= 2

    dec = store.decide_call({"action_id": "issue_refund", "caller": "agent-x", "params": {"amount": 500}}, approved=True, reviewer="ops-lead")
    assert dec["decision"] == "ALLOW_APPROVED"
    assert len(calls_seen) == fixture_eval_count + 2

    # End-to-end dag_runner pre-step gate blocks REQUIRE_HUMAN_APPROVAL until approved in ApprovalStore
    from _compose.dag_runner import run_recipe
    from _compose.catalog import build_catalog

    gated_recipe = {
        "schema": "compose_core.recipe/1",
        "recipe_id": "gated_refund_test",
        "steps": [
            {
                "id": "execute_refund",
                "harness": "harness-portal-hub",
                "args": ["eval-action", "fixtures/acme_silos/acme_kinetic_calls.json"],
                "stdout_port": "json/any",
                "requires_approval": True,
                "action_call": {"action_id": "issue_refund", "caller": "agent-y", "params": {"amount": 900}},
            }
        ],
    }
    cat = build_catalog(REPO_ROOT)
    executed_steps: list[str] = []

    def _gate_exec(*_a, **_k):
        executed_steps.append("ran")
        return 0, json.dumps({"evidence_id": "ev:ok", "facets": {}}), ""

    try:
        run_recipe(gated_recipe, workspace_root=REPO_ROOT, run_dir=tmp_path / "r_blocked", catalog=cat, executor=_gate_exec, approval_store=store)
        raise AssertionError("Expected ApprovalStore pre-step block")
    except ComposeFailure as exc:
        assert exc.failure_kind == "access"
    assert executed_steps == []

    store.decide_call({"action_id": "issue_refund", "caller": "agent-y", "params": {"amount": 900}}, approved=True, reviewer="ops-lead")
    gate_rcpt = run_recipe(gated_recipe, workspace_root=REPO_ROOT, run_dir=tmp_path / "r_ok", catalog=cat, executor=_gate_exec, approval_store=store)
    assert gate_rcpt["step_count"] == 1
    assert executed_steps == ["ran"]


def test_strict_bool_and_explicit_reviewer_enforcement(tmp_path: Path) -> None:
    from _compose.approval_store import ApprovalStore
    from _compose.contracts import parse_strict_bool

    assert parse_strict_bool("false", field="approved") is False
    assert parse_strict_bool("0", field="approved") is False
    assert parse_strict_bool("true", field="approved") is True
    try:
        parse_strict_bool("maybe", field="approved")
        raise AssertionError("Expected ValueError for non-boolean string")
    except ValueError:
        pass

    store = ApprovalStore(REPO_ROOT, store_path=tmp_path / "strict_approvals.json")
    call = {"action_id": "issue_refund", "caller": "agent-z", "params": {"amount": 400}}

    # String "false" must record DENY, never truthy ALLOW_APPROVED
    deny_rec = store.decide_call(call, approved="false", reviewer="ops-lead")  # type: ignore[arg-type]
    assert deny_rec["approved"] is False
    assert deny_rec["decision"] == "DENY"

    # Missing reviewer must fail closed
    try:
        store.decide_call({"action_id": "issue_refund", "caller": "agent-z", "params": {"amount": 401}}, approved=True, reviewer="")
        raise AssertionError("Expected ComposeFailure for empty reviewer")
    except ComposeFailure as exc:
        assert exc.failure_kind == "access"
