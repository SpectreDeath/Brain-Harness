from __future__ import annotations

import json
from pathlib import Path
import sys
import threading
import urllib.error
import urllib.request

from click.testing import CliRunner

HARNESS_ROOT = Path(__file__).resolve().parents[1]
TOOLS = HARNESS_ROOT / "_tools"
SCRIPTS = HARNESS_ROOT / ".agents" / "skills" / "agent-reach-browser-bridge" / "scripts"
for p in (TOOLS, SCRIPTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from osint_core.case_dashboard import create_case_dashboard_server  # noqa: E402
from osint_core.io_guard import TargetFailure  # noqa: E402


def _http_json(url: str, *, method: str = "GET", payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_case_dashboard_refuses_non_loopback(tmp_path: Path) -> None:
    try:
        create_case_dashboard_server(HARNESS_ROOT, cases_dir=tmp_path / "cases", host="0.0.0.0", port=0)
        raise AssertionError("Expected TargetFailure for non-loopback host")
    except TargetFailure as exc:
        assert exc.category == "unavailable"


def test_case_dashboard_end_to_end_workflow(tmp_path: Path) -> None:
    cases_dir = tmp_path / "cases"
    records_dir = tmp_path / "records"
    cap = tmp_path / "sample.eml"
    cap.write_text(
        "From: alice@example.com\nTo: bob@example.org\nSubject: Pivot Check\nMessage-ID: <1@example.com>\n\nHello\n",
        encoding="utf-8",
    )

    srv = create_case_dashboard_server(
        HARNESS_ROOT,
        cases_dir=cases_dir,
        records_dir=records_dir,
        host="127.0.0.1",
        port=0,
    )
    port = int(srv.server_address[1])
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        with urllib.request.urlopen(f"{base}/", timeout=5) as r:
            html_body = r.read().decode("utf-8")
            assert r.status == 200
            assert "OSINT Harness" in html_body
            assert "Case Manager" in html_body

        st, ov = _http_json(f"{base}/api/overview")
        assert st == 200
        assert ov["totals"]["cases"] == 0
        assert "domain" in ov["enums"]["entity_types"]

        st, c_env = _http_json(
            f"{base}/api/cases",
            method="POST",
            payload={"case_id": "CASE-UI-1", "title": "UI Managed Case", "lead": "analyst", "tags": "infra,vt"},
        )
        assert st == 200
        assert c_env["facets"]["case_record"]["data"]["case_id"] == "CASE-UI-1"

        st, e_env = _http_json(
            f"{base}/api/cases/CASE-UI-1/entities",
            method="POST",
            payload={"entity_type": "domain", "value": "Evil.Example.COM", "role": "subject", "confidence": 0.85},
        )
        assert st == 200
        assert e_env["facets"]["case_record"]["data"]["entities"][0]["value"] == "evil.example.com"

        st, t_env = _http_json(
            f"{base}/api/cases/CASE-UI-1/tasks",
            method="POST",
            payload={"title": "Check VT report", "priority": "high", "assignee": "analyst"},
        )
        assert st == 200
        assert t_env["facets"]["case_record"]["data"]["tasks"][0]["task_id"] == "T-001"

        st, tu_env = _http_json(
            f"{base}/api/cases/CASE-UI-1/task-update",
            method="POST",
            payload={"task_id": "T-001", "status": "done", "outcome": "Planned"},
        )
        assert st == 200
        assert tu_env["facets"]["case_record"]["data"]["tasks"][0]["status"] == "done"

        st, n_env = _http_json(
            f"{base}/api/cases/CASE-UI-1/notes",
            method="POST",
            payload={"note": "Seen token ghp_1234567890abcdef1234 in script", "author": "analyst"},
        )
        assert st == 200
        assert "<REDACTED:github_pat>" in n_env["facets"]["case_record"]["data"]["notes"][0]["text"]

        st, ev_env = _http_json(
            f"{base}/api/cases/CASE-UI-1/evidence",
            method="POST",
            payload={"evidence_path": str(cap), "kind": "eml", "label": "Sample EML"},
        )
        assert st == 200
        assert len(ev_env["facets"]["case_record"]["data"]["evidence"]) == 1

        st, cl_env = _http_json(
            f"{base}/api/cases/CASE-UI-1/cloud-link",
            method="POST",
            payload={"uri": "gdrive://folders/1AbCdEfGhIjKlMnOp", "label": "Vault"},
        )
        assert st == 200
        assert len(cl_env["facets"]["case_record"]["data"]["cloud_links"]) == 1

        st, en_env = _http_json(
            f"{base}/api/cases/CASE-UI-1/enrich",
            method="POST",
            payload={"indicators": ["93.184.216.34"]},
        )
        assert st == 200
        queries = en_env["facets"]["enrichment_plan"]["data"]["queries"]
        assert any(q["indicator"] == "evil.example.com" for q in queries)
        assert any(q["indicator"] == "93.184.216.34" for q in queries)

        st, s_env = _http_json(
            f"{base}/api/cases/search",
            method="POST",
            payload={"query": "evil.example.com"},
        )
        assert st == 200
        assert s_env["facets"]["case_search"]["data"]["hit_count"] == 1

        st, tr_env = _http_json(
            f"{base}/api/triage",
            method="POST",
            payload={"target": str(cap)},
        )
        assert st == 200
        assert tr_env["artifact"]["detected_kind"] == "osint_eml_headers"

        st, a_env = _http_json(
            f"{base}/api/cases/audit",
            method="POST",
            payload={"rebuild_index": True},
        )
        assert st == 200
        assert a_env["facets"]["case_audit"]["data"]["all_valid"] is True

        st, ex_env = _http_json(
            f"{base}/api/cases/CASE-UI-1/export",
            method="POST",
            payload={"sync_records": True},
        )
        assert st == 200
        assert (cases_dir / "CASE-UI-1" / "exports" / "CASE-UI-1_dossier.md").is_file()
        assert (records_dir / "case-case-ui-1.md").is_file()
        assert (records_dir / "_index.md").is_file()
        assert "evil.example.com" in ex_env["facets"]["case_dossier"]["data"]["dossier_markdown"]

        # Tamper on disk and confirm API returns HTTP 400 + fleet audit flags it
        case_file = cases_dir / "CASE-UI-1" / "case.json"
        rec = json.loads(case_file.read_text(encoding="utf-8"))
        rec["events"][0]["summary"] = "tampered"
        case_file.write_text(json.dumps(rec, indent=2), encoding="utf-8")

        st, err_body = _http_json(f"{base}/api/cases/CASE-UI-1")
        assert st == 400
        assert err_body["category"] == "integrity_mismatch"

        st, bad_audit = _http_json(f"{base}/api/cases/audit", method="POST", payload={})
        assert st == 200
        assert bad_audit["facets"]["case_audit"]["data"]["invalid_count"] == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_cli_case_dashboard_help() -> None:
    import osint_triage as cli_tr

    res = CliRunner().invoke(cli_tr.cli, ["case-dashboard", "--help"])
    assert res.exit_code == 0
    assert "8767" in res.output
