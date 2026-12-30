"""Permanent negative and benign-control tests for PiRoam #1 Item 0 (dasel #8 residuals).

1. Landscape hash parity: stale hand-edited ``cards/landscape_graph.json`` (even with a
   recomputed self-consistent SHA-256) fails ``counts_parity.check_all_count_surfaces``
   against the live-compiled graph.
2. Encoded-label guard escape: base64 (padded, urlsafe, unpadded, short, nested),
   base32, base85/ascii85, URL percent-encoding (single, full, double, ``+``),
   hex/unicode/HTML escapes, hex/separated-hex blobs, and letter-spacing (space, dot,
   dash, underscore) are canonicalized before guard reconciliation at value, key,
   nested-container, and ``declared_label`` positions; benign declared base64 with
   bound clean content completes cleanly while declared-encoding-with-bad-content and
   undeclared-encoding-with-bound-content fail closed.
3. Completeness-shape probes: absent/zero denominator + whole-scope label = unknown;
   declared-vs-present mismatch both directions; evidence-by-label & alias variants;
   absent/degenerate supporting counts.
"""

from __future__ import annotations

import base64
import copy
import json
from pathlib import Path
import shutil
import sys

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import counts_parity as cp  # noqa: E402
from _compose import doc_roundtrip_fidelity as drf  # noqa: E402
from _compose import landscape_kg as lkg  # noqa: E402
from _compose import record_binding_guard as rbg  # noqa: E402


def test_item0_landscape_live_hash_parity_and_stale_detection(tmp_path: Path) -> None:
    # Live repo must match live-compiled landscape_sha256 with zero parity issues.
    live_graph = lkg.compile_landscape_graph(_REPO_ROOT)
    disk_graph = json.loads((_REPO_ROOT / "cards" / "landscape_graph.json").read_text(encoding="utf-8"))
    assert disk_graph["landscape_sha256"] == live_graph["landscape_sha256"]
    assert disk_graph["declared_capability_count"] == live_graph["declared_capability_count"]
    assert disk_graph["unique_declared_capability_count"] == live_graph["unique_declared_capability_count"]
    issues = cp.check_all_count_surfaces(_REPO_ROOT)
    assert not issues, issues

    # Copy minimal workspace metadata and tamper landscape_graph.json with a self-consistent
    # but stale SHA-256 (hand-edited capability list). check_all_count_surfaces MUST catch it.
    ws = tmp_path / "ws"
    (ws / "cards" / "benchmarks").mkdir(parents=True)
    (ws / "recipes").mkdir(parents=True)
    shutil.copy2(_REPO_ROOT / "connections.json", ws / "connections.json")
    shutil.copy2(_REPO_ROOT / "catalog.json", ws / "catalog.json")
    shutil.copy2(
        _REPO_ROOT / "cards" / "benchmarks" / "landscape_scenarios.json",
        ws / "cards" / "benchmarks" / "landscape_scenarios.json",
    )
    tampered = copy.deepcopy(disk_graph)
    hname = sorted(tampered["harnesses"])[0]
    tampered["harnesses"][hname]["capabilities"].append("phantom-hand-edited-cap")
    tampered["declared_capability_count"] += 1
    tampered["unique_declared_capability_count"] += 1
    body = {k: v for k, v in tampered.items() if k != "landscape_sha256"}
    tampered["landscape_sha256"] = cp._sha256_hex(cp._canonical_json(body))
    (ws / "cards" / "landscape_graph.json").write_text(json.dumps(tampered), encoding="utf-8")

    # Even though self-hash matches its own body, live-compiled parity MUST flag it.
    assert cp.verify_landscape_header_and_hash_parity(tampered) == []
    # Minimal mock of compile_landscape_graph via monkeypatching the target module
    orig_compile = lkg.compile_landscape_graph
    try:
        lkg.compile_landscape_graph = lambda root, **kw: live_graph
        stale_issues = cp.check_all_count_surfaces(ws)
    finally:
        lkg.compile_landscape_graph = orig_compile
    assert any("stale landscape_sha256=" in i for i in stale_issues), stale_issues


def test_item0_encoded_label_guard_escapes_all_positions() -> None:
    bad_val_payloads = [
        ("plain", {"x_blob": "Quantum Banana"}),
        ("b64", {"x_blob": base64.b64encode(b"Quantum Banana").decode()}),
        ("b64_urlsafe_unpadded", {"x_blob": base64.urlsafe_b64encode(b"Quantum Banana").decode().rstrip("=")}),
        ("b64_short", {"x_blob": base64.b64encode(b"fake").decode()}),
        ("b64_tiny", {"x_blob": base64.b64encode(b"no").decode()}),
        ("b64_of_url", {"x_blob": base64.b64encode(b"Quantum%20Banana").decode()}),
        ("b32", {"x_blob": base64.b32encode(b"Quantum Banana").decode()}),
        ("b85", {"x_blob": base64.b85encode(b"Quantum Banana").decode()}),
        ("a85", {"x_blob": base64.a85encode(b"Quantum Banana").decode()}),
        ("url_single", {"x_blob": "Quantum%20Banana"}),
        ("url_plus", {"x_blob": "Quantum+Banana"}),
        ("url_full", {"x_blob": "%51%75%61%6E%74%75%6D%20%42%61%6E%61%6E%61"}),
        ("url_double", {"x_blob": "%2551%2575%2561%256E%2574%2575%256D%2520%2542%2561%256E%2561%256E%2561"}),
        ("hex_escape", {"x_blob": r"\x51\x75\x61\x6e\x74\x75\x6d\x20\x42\x61\x6e\x61\x6e\x61"}),
        ("uni_escape", {"x_blob": r"\u0051\u0075\u0061\u006e\u0074\u0075\u006d"}),
        ("html_entity", {"x_blob": "&#81;&#117;&#97;&#110;&#116;&#117;&#109; Banana"}),
        ("hex_blob", {"x_blob": b"Quantum Banana".hex()}),
        ("hex_sep", {"x_blob": ":".join(f"{b:02x}" for b in b"Quantum Banana")}),
        ("letter_spaced", {"x_blob": "Q u a n t u m  B a n a n a"}),
        ("letter_spaced_bound", {"items": [{"item_id": "alpha-1", "note": "Q u a n t u m  B a n a n a"}]}),
        ("letter_dot", {"x_blob": "Q.u.a.n.t.u.m.B.a.n.a.n.a"}),
        ("letter_dash", {"x_blob": "Q-u-a-n-t-u-m-B-a-n-a-n-a"}),
        ("letter_under", {"x_blob": "Q_u_a_n_t_u_m_B_a_n_a_n_a"}),
        ("rot13", {"x_blob": "Dhbaghz Onanan"}),
        ("reversed", {"x_blob": "ananaB mutnauQ"}),
        ("nested_b64_in_list", {"items": [{"item_id": "alpha-1", "tags": [base64.b64encode(b"Quantum Banana").decode()]}]}),
        ("nested_url_in_dict", {"items": [{"item_id": "alpha-1", "meta": {"tag": "Quantum%20Banana"}}]}),
        ("b64_secret", {"x_blob": base64.b64encode(("ghp_" + "C" * 36).encode()).decode()}),
    ]
    for name, rec in bad_val_payloads:
        v, fs, _, _ = rbg.guard_favourable_verdict(
            surface="doc_roundtrip_fidelity",
            candidate_verdict="complete_fidelity_verified",
            records=rec,
        )
        assert v != "complete_fidelity_verified", f"value escape leaked ({name}): {rec!r}"
        assert fs, f"value escape missing findings ({name})"
        assert all("ghp_" not in f.reason for f in fs)

    # Key position escapes
    bad_key_payloads = [
        ("b64_key", {base64.b64encode(b"Quantum Banana").decode(): 1}),
        ("b64_nested_key", {"items": [{"item_id": "alpha-1", "meta": {base64.b64encode(b"Quantum Banana").decode(): 1}}]}),
        ("b32_key", {base64.b32encode(b"Quantum Banana").decode(): 1}),
        ("url_key", {"Quantum%20Banana": 1}),
        ("url_plus_key", {"Quantum+Banana": 1}),
        ("hex_key", {b"Quantum Banana".hex(): 1}),
        ("letter_spaced_key", {"Q u a n t u m  B a n a n a": 1}),
        ("letter_dot_key", {"Q.u.a.n.t.u.m.B.a.n.a.n.a": 1}),
        ("b64_secret_key", {base64.b64encode(("ghp_" + "D" * 36).encode()).decode(): 1}),
    ]
    for name, rec in bad_key_payloads:
        v, fs, _, _ = rbg.guard_favourable_verdict(
            surface="doc_roundtrip_fidelity",
            candidate_verdict="complete_fidelity_verified",
            records=rec,
        )
        assert v != "complete_fidelity_verified", f"key escape leaked ({name}): {rec!r}"
        assert fs, f"key escape missing findings ({name})"

    # declared_label position escapes
    for lbl in (
        base64.b64encode(b"Quantum Banana").decode(),
        "Quantum%20Banana",
        "Q u a n t u m  B a n a n a",
        b"Quantum Banana".hex(),
        base64.b64encode(b"not verified").decode(),
    ):
        v, fs, _, _ = rbg.guard_favourable_verdict(
            surface="doc_roundtrip_fidelity",
            candidate_verdict="complete_fidelity_verified",
            records={"items": [{"item_id": "alpha-1"}]},
            declared_label=lbl,
        )
        assert v != "complete_fidelity_verified", f"declared_label escape leaked: {lbl!r}"
        assert fs


def test_item0_benign_declared_base64_control_and_boundaries() -> None:
    b64_bound = base64.b64encode(b"alpha-1").decode()
    b64_unbound = base64.b64encode(b"Quantum Banana").decode()
    b64_secret = base64.b64encode(("ghp_" + "E" * 36).encode()).decode()

    # Declared encoding + bound clean content MUST complete cleanly.
    v_ok, fs_ok, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records={"items": [{"item_id": "alpha-1", "payload_b64": b64_bound}]},
        declared_transfer_encodings={"payload_b64": "base64"},
    )
    assert v_ok == "complete_fidelity_verified"
    assert fs_ok == []

    # Declared encoding + forbidden content MUST still block.
    v_bad, fs_bad, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records={"items": [{"item_id": "alpha-1", "payload_b64": b64_unbound}]},
        declared_transfer_encodings={"payload_b64": "base64"},
    )
    assert v_bad != "complete_fidelity_verified"
    assert fs_bad

    # Declared encoding + secret content MUST block without leaking secret.
    v_sec, fs_sec, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records={"items": [{"item_id": "alpha-1", "payload_b64": b64_secret}]},
        declared_transfer_encodings={"payload_b64": "base64"},
    )
    assert v_sec != "complete_fidelity_verified"
    assert any(f.severity == "block" for f in fs_sec)
    assert all("ghp_" not in f.reason for f in fs_sec)

    # Undeclared encoding + bound content MUST NOT silently pass.
    v_und, fs_und, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records={"items": [{"item_id": "alpha-1", "payload_b64": b64_bound}]},
    )
    assert v_und == "unknown_incomplete"
    assert any(f.reason == "undeclared_encoded_field_value" for f in fs_und)

    # Invalid base64 under declared encoding fails closed.
    v_inv, fs_inv, _, _ = rbg.guard_favourable_verdict(
        surface="doc_roundtrip_fidelity",
        candidate_verdict="complete_fidelity_verified",
        records={"items": [{"item_id": "alpha-1", "payload_b64": "not!valid!base64"}]},
        declared_transfer_encodings={"payload_b64": "base64"},
    )
    assert v_inv == "unknown_incomplete"
    assert fs_inv


def test_item0_completeness_shape_probes_on_drf() -> None:
    fx = json.loads((_REPO_ROOT / "harness-portal-hub" / "fixtures" / "doc_roundtrip_fidelity_manifest.json").read_text(encoding="utf-8"))
    rc = copy.deepcopy(fx["cases"][0])
    base_kw = dict(
        run_id=rc["run_id"],
        surface=rc["surface"],
        node_id=fx["node_id"],
        transforms=rc["transforms"],
        parts=rc["parts"],
        spot_checks=rc["spot_checks"],
        declared_total_transforms=rc["declared_total_transforms"],
        as_of_utc=fx["as_of_utc"],
        policy=rc.get("policy"),
    )
    # Benign control passes
    assert drf.evaluate_doc_roundtrip_fidelity(**base_kw)["verdict"] == "complete_fidelity_verified"

    # 1. Absent / zero denominator + whole-scope label = unknown (never clean)
    for bad_denom in (None, 0):
        for scope_lbl in ("whole_fleet", "all_transforms", "complete_corpus", "entire-suite"):
            rep = drf.evaluate_doc_roundtrip_fidelity(
                **{**base_kw, "transforms": [], "parts": [], "spot_checks": [], "declared_total_transforms": bad_denom},
                declared_label=scope_lbl,
            )
            assert rep["verdict"] != "complete_fidelity_verified", (bad_denom, scope_lbl, rep["verdict"])
            assert rep["verdict"] in ("unknown_incomplete", "unknown_polarity") or "refused" in rep["verdict"]

    # 2. Declared-vs-present mismatch in BOTH directions
    rep_hi = drf.evaluate_doc_roundtrip_fidelity(
        **{**base_kw, "declared_total_transforms": len(rc["transforms"]) + 2}
    )
    assert rep_hi["verdict"] != "complete_fidelity_verified"
    rep_lo = drf.evaluate_doc_roundtrip_fidelity(
        **{**base_kw, "declared_total_transforms": max(0, len(rc["transforms"]) - 1)}
    )
    assert rep_lo["verdict"] != "complete_fidelity_verified"

    # 3. Evidence-by-label and alias variants
    for ev_lbl in ("declared_done", "skip", "todo", "pass_by_label", "looks_complete", "mostly_faithful"):
        rep_ev = drf.evaluate_doc_roundtrip_fidelity(**base_kw, declared_label=ev_lbl)
        assert rep_ev["verdict"] != "complete_fidelity_verified", (ev_lbl, rep_ev["verdict"])

    # 4. Absent / degenerate supporting counts (spot_checks removed on formula transform, or None annotations)
    bad_tr = copy.deepcopy(rc["transforms"])
    bad_tr[0]["tracked_changes_in"] = None
    # Unsealed/tampered mutation MUST raise (never silently pass)
    import pytest
    with pytest.raises(drf.DocRoundtripFailure):
        drf.evaluate_doc_roundtrip_fidelity(**{**base_kw, "transforms": bad_tr})
    # Even when properly re-sealed, absent supporting counts MUST yield unknown_incomplete
    bad_tr[0]["transform_seal"] = drf.compute_transform_seal({k: v for k, v in bad_tr[0].items() if k != "transform_seal"})
    rep_deg = drf.evaluate_doc_roundtrip_fidelity(**{**base_kw, "transforms": bad_tr})
    assert rep_deg["verdict"] != "complete_fidelity_verified"
    assert rep_deg["verdict"] == "unknown_incomplete"

    bad_sc_kw = {**base_kw, "spot_checks": []}
    if any(t.get("has_formulas") for t in rc["transforms"]):
        rep_no_sc = drf.evaluate_doc_roundtrip_fidelity(**bad_sc_kw)
        assert rep_no_sc["verdict"] != "complete_fidelity_verified"
