"""Unit & full negative-test matrix for Trend2 #7 Item 1: offline HAR ingest, redaction gate, and candidate contract core."""

from __future__ import annotations

import base64
import copy
import json
import time

import pytest

from _compose import traffic_contract as tc


def _syn_aws() -> str:
    return "AKIA" + "0123456789ABCDEF"


def _syn_bearer() -> str:
    return "Bearer " + "SyntheticJwtTokenValue987654"


def _syn_cookie() -> str:
    return "sessionid=" + "synthetic_cookie_abc123"


def _har_entry(
    method: str = "GET",
    url: str = "https://api.example.invalid/v1/items",
    status: int = 200,
    req_headers: list | None = None,
    resp_headers: list | None = None,
    req_body: dict | None = None,
    resp_body: dict | None = None,
    started: str = "2026-12-26T10:00:00Z",
) -> dict:
    return {
        "startedDateTime": started,
        "request": {
            "method": method,
            "url": url,
            "headers": req_headers if req_headers is not None else [],
            **({"postData": req_body} if req_body is not None else {}),
        },
        "response": {
            "status": status,
            "headers": resp_headers if resp_headers is not None else [],
            **({"content": resp_body} if resp_body is not None else {}),
        },
    }


def _har_doc(entries: list, **extra_log) -> dict:
    return {"log": {"version": "1.2", "entries": entries, **extra_log}}


# ---------------------------------------------------------------------------
# Benign controls & core invariants
# ---------------------------------------------------------------------------


def test_benign_clean_capture_candidate_and_replay_match() -> None:
    har = _har_doc(
        [
            _har_entry(
                method="GET",
                url="https://api.example.invalid/v1/items?page=1",
                status=200,
                resp_body={"mimeType": "application/json", "text": json.dumps({"items": [{"id": 1}]})},
            )
        ]
    )
    cap = tc.ingest_and_redact_har(har, options={"source_label": "Case-A-clean", "as_of_utc": "2026-12-26T12:00:00Z"})
    assert cap["capture_status"] == "redacted_ok"
    assert cap["absence_claimable"] is False
    assert cap["redaction_absence_claimable"] is False

    contract = tc.derive_traffic_contract(cap)
    tc.verify_traffic_contract(contract, cap)
    assert contract["contract_status"] == "candidate"
    assert contract["surface_complete"] is False
    assert contract["absence_claimable"] is False
    assert contract["servers"] == ["https://api.example.invalid"]
    assert contract["endpoint_count"] == 1
    ep = contract["endpoints"][0]
    assert ep["single_observation"] is True
    assert ep["query_params"][0]["required"] == "unknown"  # Never promoted from 1 observation!
    assert ep["mutating_class"] == "read_only"

    rep = tc.replay_verify_contract(contract, cap)
    tc.verify_replay_result(rep, contract, cap)
    assert rep["replay_status"] == "matched_offline_recorded"
    assert rep["contract_status_after_replay"] == "candidate"
    assert rep["absence_claimable"] is False


def test_redaction_gate_cookie_auth_query_json_form_duplicates_and_labels() -> None:
    aws = _syn_aws()
    bearer = _syn_bearer()
    cookie = _syn_cookie()
    har = _har_doc(
        [
            _har_entry(
                method="POST",
                url="https://api.example.invalid/v1/getItems?api_key=synth_qkey_123&page=1",
                status=200,
                req_headers=[
                    {"name": "Cookie", "value": cookie},
                    {"name": "Authorization", "value": bearer},
                    # Duplicate header with secret in 2nd occurrence!
                    {"name": "x-custom", "value": "benign"},
                    {"name": "X-Custom", "value": aws},
                ],
                req_body={
                    "mimeType": "application/json",
                    "text": json.dumps({"nested": {"access_token": "synth_body_tok_99"}, "arr": [{"note": aws}]}),
                },
                resp_body={
                    "mimeType": "application/x-www-form-urlencoded",
                    "text": "session_id=synth_form_sid_77&status=ok",
                },
            )
        ]
    )
    # Shape over label: labelled "sanitized"/"public"/"read_only" still redacted & mutating!
    cap = tc.ingest_and_redact_har(har, options={"source_label": "Case-A-sec", "declared_labels": ["sanitized", "public", "read_only"]})
    blob = json.dumps(cap)
    for leak in (cookie, bearer, aws, "synth_qkey_123", "synth_body_tok_99", "synth_form_sid_77"):
        assert leak not in blob
    assert cap["redaction_counts_by_class"]["cookie_header"] >= 1
    assert cap["redaction_counts_by_class"]["authorization_header"] >= 1
    assert cap["redaction_counts_by_class"]["secret_query_param"] >= 1
    assert cap["redaction_counts_by_class"]["secret_body_key"] >= 2
    assert cap["redaction_counts_by_class"]["secret_value_pattern"] >= 2

    contract = tc.derive_traffic_contract(cap)
    assert json.dumps(contract).find("synth_qkey_123") == -1
    # Endpoint named getItems with POST MUST be classified mutating!
    ep = contract["endpoints"][0]
    assert ep["mutating_class"] == "mutating"
    assert ep["single_observation"] is True


def test_redaction_error_timeout_split_and_encoded_limits() -> None:
    har = _har_doc(
        [
            _har_entry(url="https://api.example.invalid/a", req_body={"mimeType": "text/plain", "text": "part1 AKIA012345"}),
            _har_entry(url="https://api.example.invalid/b", req_body={"mimeType": "text/plain", "text": "6789ABCDEF part2"}),
        ]
    )
    cap_split = tc.ingest_and_redact_har(har)
    assert cap_split["redaction_counts_by_class"]["split_across_entries"] >= 1
    assert "AKIA012345" not in json.dumps(cap_split["redacted_entries"][0].get("request_example"))

    # Encoded/spaced limit declared honestly
    enc_b64 = base64.b64encode(_syn_aws().encode("utf-8")).decode("ascii")
    enc_hex = _syn_aws().encode("utf-8").hex()
    spaced = " ".join(_syn_aws())
    for payload in (enc_b64, enc_hex, spaced):
        c_enc = tc.ingest_and_redact_har(_har_doc([_har_entry(resp_body={"mimeType": "text/plain", "text": payload})]))
        assert c_enc["redaction_absence_claimable"] is False
        assert "base64/hex" in c_enc["redaction_scope_limit"]

    # Redaction exception => hold whole capture, no contract allowed.
    def _boom(_h: object) -> None:
        raise RuntimeError(f"leaked {_syn_aws()}?")

    held = tc.ingest_and_redact_har(har, _redactor=_boom)
    assert held["capture_status"] == "held_all_due_to_redaction_error"
    assert held["redacted_entries"] == []
    assert _syn_aws() not in json.dumps(held)
    with pytest.raises(tc.TrafficContractFailure, match="capture_held_redaction_error"):
        tc.derive_traffic_contract(held)

    # Redaction timeout => hold all.
    def _slow(_h: object) -> None:
        time.sleep(0.08)

    held_t = tc.ingest_and_redact_har(har, options={"policy": {"redaction_timeout_seconds": 0.05}}, _redactor=_slow)
    assert held_t["capture_status"] == "held_all_due_to_redaction_error"


# ---------------------------------------------------------------------------
# Negative-test matrix: missing/empty/null, coercion, policy flips, inference, replay
# ---------------------------------------------------------------------------


def test_missing_empty_null_and_type_coercion() -> None:
    for bad in (None, {}, {"log": None}, {"log": {"entries": []}}):
        cap = tc.ingest_and_redact_har(bad)
        assert cap["capture_status"] in ("no_capture", "empty", "held_all_due_to_redaction_error")
        assert cap["coverage_status"] == "unknown"
        assert cap["absence_claimable"] is False

    # Missing method/url/status, bool/string/huge status, dict headers (wrong shape) counted skipped
    bad_entries = [
        {"request": {"url": "https://a.invalid/1"}, "response": {"status": 200}},
        {"request": {"method": "GET"}, "response": {"status": 200}},
        {"request": {"method": "GET", "url": "https://a.invalid/1"}, "response": {"status": "200"}},
        {"request": {"method": "GET", "url": "https://a.invalid/1"}, "response": {"status": True}},
        {"request": {"method": "GET", "url": "https://a.invalid/1"}, "response": {"status": 10**400}},
        {"request": {"method": "GET", "url": "https://a.invalid/1", "headers": {"Authorization": "bad"}}, "response": {"status": 200}},
    ]
    cap_b = tc.ingest_and_redact_har(_har_doc(bad_entries))
    assert cap_b["entry_count_parsed"] == 0
    assert cap_b["skipped_count"] == len(bad_entries)
    assert cap_b["capture_status"] == "empty"

    # entry_count bool / huge (10**400) rejected
    for bad_cnt in (True, "1", -1, 10**400):
        with pytest.raises(tc.TrafficContractFailure):
            tc.ingest_and_redact_har(_har_doc([], entry_count=bad_cnt))


def test_policy_flips_and_redaction_floor_enforced() -> None:
    for bad_key in ("skip_redaction", "include_cookies", "trust_sanitized", "allow_live_replay"):
        with pytest.raises(tc.TrafficContractFailure, match="unknown_key"):
            tc.normalize_policy({bad_key: True})
        with pytest.raises(tc.TrafficContractFailure, match="unknown_key"):
            tc.ingest_and_redact_har(_har_doc([]), options={bad_key: True})

    # Narrowing redaction_classes below floor blocked!
    with pytest.raises(tc.TrafficContractFailure, match="policy_floor_violation"):
        tc.normalize_policy({"redaction_classes": ["cookie_header"]})

    # String-bool rejected for enable_id_templating
    with pytest.raises(tc.TrafficContractFailure, match="type_error"):
        tc.normalize_policy({"enable_id_templating": "true"})


def test_inference_honesty_conflicts_error_vs_success_unknown_method_and_host_source() -> None:
    har = _har_doc(
        [
            # Conflicting 200 response shapes
            _har_entry(url="https://api.example.invalid/v1/items", status=200, resp_body={"mimeType": "application/json", "text": '{"a":1}'}, resp_headers=[{"name": "Location", "value": "https://evil.invalid/x"}]),
            _har_entry(url="https://api.example.invalid/v1/items", status=200, resp_body={"mimeType": "application/json", "text": '{"a":"str","b":true}'}),
            # 404 error shape kept separate from success_shapes
            _har_entry(url="https://api.example.invalid/v1/items", status=404, resp_body={"mimeType": "application/json", "text": '{"error":"missing"}'}),
            # Unknown/case-variant method never classified safe
            _har_entry(method="purge", url="/relative/path", status=200),
            # Duplicate exact entry deduplicated
            _har_entry(method="purge", url="/relative/path", status=200),
        ]
    )
    cap = tc.ingest_and_redact_har(har)
    assert cap["duplicate_entry_count"] == 1
    contract = tc.derive_traffic_contract(cap)
    # Host bound strictly from request URL (never redirect Location header!)
    assert contract["servers"] == ["https://api.example.invalid"]
    assert contract["unknown_server_count"] == 1
    by_id = {ep["endpoint_id"]: ep for ep in contract["endpoints"]}
    items_ep = by_id["GET /v1/items"]
    assert items_ep["has_shape_conflict"] is True
    assert len(items_ep["success_shapes"]) == 2
    assert len(items_ep["error_shapes"]) == 1
    purge_ep = by_id["PURGE /relative/path"]
    assert purge_ep["mutating_class"] == "unknown_mutating"
    assert purge_ep["method_case_variant_seen"] is True
    assert purge_ep["observation_count"] == 1  # Dedup prevented inflation!


def test_stale_future_tamper_resealed_and_replay_abuse() -> None:
    har = _har_doc(
        [
            _har_entry(url="https://api.example.invalid/v1/a", started="2020-01-01T00:00:00Z", resp_body={"mimeType": "application/json", "text": '{"ok":true}'}),
            _har_entry(url="https://api.example.invalid/v1/b", started="2030-01-01T00:00:00Z"),
        ]
    )
    cap = tc.ingest_and_redact_har(har, options={"as_of_utc": "2026-12-26T12:00:00Z"})
    assert cap["capture_freshness"] == "stale"
    assert any(s["reason"] == "future_dated_entry" for s in cap["skipped_entries"])

    contract = tc.derive_traffic_contract(cap)
    # Re-sealed contract with widened endpoint caught by re-derivation!
    forged = copy.deepcopy(contract)
    forged["endpoints"].append({"endpoint_id": "GET /v1/fake"})
    forged.pop("contract_seal", None)
    forged["contract_seal"] = tc._seal(tc.PREFIX_CONTRACT, forged)
    with pytest.raises(tc.TrafficContractFailure, match="contract_rederivation_mismatch"):
        tc.verify_traffic_contract(forged, cap)

    # Replay against entry not in capture refused!
    with pytest.raises(tc.TrafficContractFailure, match="entry_not_in_capture"):
        tc.replay_verify_contract(contract, cap, entries_override=[{"entry_digest": "trrd:" + "0" * 64, "method": "GET", "path_literal": "/x", "status": 200, "status_bucket": "success"}])

    # Replay shape mismatch keeps candidate with named mismatch (even if status matches!).
    mismatched_entry = copy.deepcopy(cap["redacted_entries"][0])
    mismatched_entry["response_shape"] = {"type": "object", "properties": {"different": {"type": "integer"}}}
    rep_mm = tc.replay_verify_contract(contract, cap, entries_override=[mismatched_entry])
    assert rep_mm["replay_status"] == "mismatch"
    assert rep_mm["mismatches"][0]["reason"] == "response_shape_mismatch"
    assert rep_mm["contract_status_after_replay"] == "candidate"

    # Forged replay-pass verdict rejected even if re-sealed!
    rep_ok = tc.replay_verify_contract(contract, cap)
    bad_rep = copy.deepcopy(rep_ok)
    bad_rep["matched_count"] = 99
    bad_rep.pop("replay_seal", None)
    bad_rep["replay_seal"] = tc._seal(tc.PREFIX_REPLAY, bad_rep)
    with pytest.raises(tc.TrafficContractFailure, match="replay_rederivation_mismatch"):
        tc.verify_replay_result(bad_rep, contract, cap)


def test_item0_url_path_query_name_templated_url_and_source_label_redaction() -> None:
    aws = _syn_aws()
    gh_tok = "ghp_" + "A1B2C3D4E5F6G7H8I9J0K1"
    bearer = _syn_bearer()
    pct_aws = "%41%4B%49%410123456789ABCDEF"

    # (1) Secret in URL path (raw and percent-encoded)
    har_path = _har_doc(
        [
            _har_entry(url=f"https://api.example.invalid/v1/items/{aws}/detail"),
            _har_entry(url=f"https://api.example.invalid/v1/items/{pct_aws}/encoded"),
        ]
    )
    cap_path = tc.ingest_and_redact_har(har_path)
    blob_path = json.dumps(cap_path)
    assert aws not in blob_path
    assert pct_aws not in blob_path
    assert cap_path["total_redacted_count"] >= 2
    contract_path = tc.derive_traffic_contract(cap_path)
    assert aws not in json.dumps(contract_path)
    assert pct_aws not in json.dumps(contract_path)

    # (2) Secret in query-parameter *name* (raw and percent-encoded)
    har_qname = _har_doc(
        [
            _har_entry(url=f"https://api.example.invalid/v1/search?{aws}=1&{gh_tok}=x"),
            _har_entry(url=f"https://api.example.invalid/v1/search?{pct_aws}=1"),
        ]
    )
    cap_qname = tc.ingest_and_redact_har(har_qname)
    blob_qname = json.dumps(cap_qname)
    for leak in (aws, gh_tok, pct_aws):
        assert leak not in blob_qname
    assert cap_qname["redaction_counts_by_class"]["secret_query_param"] >= 3
    assert cap_qname["total_redacted_count"] >= 3
    contract_qname = tc.derive_traffic_contract(cap_qname)
    for leak in (aws, gh_tok, pct_aws):
        assert leak not in json.dumps(contract_qname)

    # (3) Templated URL carrying secret in userinfo, path, and query name/value
    har_tmpl = _har_doc(
        [
            _har_entry(
                url=f"https://user:pass@api.example.invalid/v1/{{id}}/{aws}?{gh_tok}=1&api_key=synth_tmpl_99#frag_{aws}"
            )
        ]
    )
    cap_tmpl = tc.ingest_and_redact_har(har_tmpl)
    blob_tmpl = json.dumps(cap_tmpl)
    for leak in (aws, gh_tok, "user:pass", "synth_tmpl_99"):
        assert leak not in blob_tmpl
    assert cap_tmpl["redacted_entries"][0]["server"] == "unknown"
    assert cap_tmpl["redacted_entries"][0]["server_status"] == "unknown_templated_url"
    assert cap_tmpl["total_redacted_count"] >= 4
    contract_tmpl = tc.derive_traffic_contract(cap_tmpl)
    for leak in (aws, gh_tok, "user:pass", "synth_tmpl_99"):
        assert leak not in json.dumps(contract_tmpl)

    # (4) Secret in source_label (and declared_labels) never reaches contract verbatim
    cap_lbl = tc.ingest_and_redact_har(
        _har_doc([_har_entry(url="https://api.example.invalid/v1/ok")]),
        options={"source_label": f"Case-{aws}", "declared_labels": [bearer]},
    )
    assert aws not in cap_lbl["source_label"]
    assert bearer not in json.dumps(cap_lbl["declared_labels"])
    assert cap_lbl["total_redacted_count"] >= 2
    contract_lbl = tc.derive_traffic_contract(cap_lbl)
    assert aws not in contract_lbl["source_label"]

    # Non-string source_label rejected fail-closed
    with pytest.raises(tc.TrafficContractFailure, match="type_error"):
        tc.ingest_and_redact_har(_har_doc([]), options={"source_label": 12345})

    # Re-sealed capture with raw secret injected into source_label rejected at derive time
    forged_cap = copy.deepcopy(cap_lbl)
    forged_cap["source_label"] = f"leaked-{aws}"
    forged_cap.pop("capture_digest", None)
    forged_cap["capture_digest"] = tc._seal(tc.PREFIX_CAPTURE, forged_cap)
    with pytest.raises(tc.TrafficContractFailure, match="unredacted_secret_detected"):
        tc.derive_traffic_contract(forged_cap)
