"""Comprehensive unit & negative-matrix tests for Dasel #1 conversion loss ledger core."""

from __future__ import annotations

import copy
import hashlib
import math
from pathlib import Path
import sys

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import conversion_loss_ledger as cll  # noqa: E402

T_1 = "2026-12-29T18:30:00Z"
T_AS_OF = "2026-12-30T00:00:00Z"
DIG_A = "sha256:" + hashlib.sha256(b'{"id":"Case-A","name":"alpha"}').hexdigest()
DIG_B = "sha256:" + hashlib.sha256(b'{"id":"Case-A","name":"beta"}').hexdigest()


def _faithful_bundle(audit_id: str = "cll-a-faithful") -> dict:
    sf = cll.build_format_record(
        format_id="fmt-src-json", audit_id=audit_id, format_name="json", side="source", recorded_at_utc=T_1
    )
    tf = cll.build_format_record(
        format_id="fmt-tgt-xml", audit_id=audit_id, format_name="xml", side="target", recorded_at_utc=T_1
    )
    cv = cll.build_converter_version_record(
        version_id="ver-1", audit_id=audit_id, converter_name="stdlib-bridge", version="1.0.0", recorded_at_utc=T_1
    )
    doc = cll.build_document_record(
        document_id="doc-1",
        audit_id=audit_id,
        label="Document doc-1",
        source_format_id="fmt-src-json",
        target_format_id="fmt-tgt-xml",
        converter_version_id="ver-1",
        source_format="json",
        target_format="xml",
        converter_version="1.0.0",
        source_digest=DIG_A,
        target_digest=DIG_A,
        round_trip_claimed=True,
        round_trip_status="equal",
        round_trip_digest=DIG_A,
        source_payload={"id": "Case-A", "name": "alpha"},
        target_payload={"id": "Case-A", "name": "alpha"},
        round_trip_payload={"id": "Case-A", "name": "alpha"},
        nodes_in=2,
        nodes_out=2,
        dropped_count=0,
        transformed_count=0,
        doc_status="converted",
        rationale_text="Document doc-1 conversion verified and reconciled for declared format.",
        recorded_at_utc=T_1,
    )
    n1 = cll.build_node_record(
        node_id="node-1", audit_id=audit_id, document_id="doc-1", path="$.id",
        source_digest=DIG_A, node_type="str", disposition="preserved", recorded_at_utc=T_1,
    )
    n2 = cll.build_node_record(
        node_id="node-2", audit_id=audit_id, document_id="doc-1", path="$.name",
        source_digest=DIG_A, node_type="str", disposition="preserved", recorded_at_utc=T_1,
    )
    inv = cll.build_inventory_record(
        inventory_id="inv-1",
        audit_id=audit_id,
        recorded_at_utc=T_1,
        expected_document_ids=["doc-1"],
        expected_source_format_ids=["fmt-src-json"],
        expected_target_format_ids=["fmt-tgt-xml"],
        expected_converter_version_ids=["ver-1"],
        expected_node_ids=["node-1", "node-2"],
        expected_loss_class_ids=[],
        expected_dropped_ids=[],
        expected_transformed_ids=[],
        expected_unrepresentable_ids=[],
        expected_round_trip_diff_ids=[],
        expected_failed_document_ids=[],
        expected_loss_classes_covered=cll.LOSS_CLASSES,
        zero_loss_expected=True,
    )
    return {
        "audit_id": audit_id,
        "inventory": inv,
        "source_formats": [sf],
        "target_formats": [tf],
        "converter_versions": [cv],
        "documents": [doc],
        "nodes": [n1, n2],
        "loss_records": [],
        "dropped_nodes": [],
        "transformed_nodes": [],
        "unrepresentable_records": [],
        "round_trip_diffs": [],
        "failed_documents": [],
        "as_of_utc": T_AS_OF,
    }


def _rebind_inv(b: dict, *, zero_loss_expected: bool = False, loss_classes: tuple[str, ...] = cll.LOSS_CLASSES) -> None:
    b["inventory"] = cll.build_inventory_record(
        inventory_id="inv-1",
        audit_id=b["audit_id"],
        recorded_at_utc=T_1,
        expected_document_ids=[d["document_id"] for d in b["documents"]],
        expected_source_format_ids=[f["format_id"] for f in b["source_formats"]],
        expected_target_format_ids=[f["format_id"] for f in b["target_formats"]],
        expected_converter_version_ids=[v["version_id"] for v in b["converter_versions"]],
        expected_node_ids=[n["node_id"] for n in b["nodes"]],
        expected_loss_class_ids=[x["loss_id"] for x in b["loss_records"]],
        expected_dropped_ids=[x["dropped_id"] for x in b["dropped_nodes"]],
        expected_transformed_ids=[x["transformed_id"] for x in b["transformed_nodes"]],
        expected_unrepresentable_ids=[x["unrepresentable_id"] for x in b["unrepresentable_records"]],
        expected_round_trip_diff_ids=[x["diff_id"] for x in b["round_trip_diffs"]],
        expected_failed_document_ids=[x["failed_id"] for x in b["failed_documents"]],
        expected_loss_classes_covered=loss_classes,
        zero_loss_expected=zero_loss_expected,
    )


def test_benign_faithful_lossy_and_shuffle_determinism() -> None:
    b = _faithful_bundle()
    rep = cll.evaluate_conversion_loss_ledger(**b)
    assert rep["verdict"] == "conversion_complete_verified"
    assert rep["faithful"] is True
    assert rep["seamless_claim_valid"] is False
    assert rep["absence_claimable"] is False
    assert rep["node_accounting"]["reconciled"] is True
    assert rep["denominator"]["document_count"] == 1
    assert cll.verify_report_seal(rep, source_kwargs=b)["source_binding_verified"] is True

    # Shuffled node order yields identical verdict and counts.
    b_shuf = copy.deepcopy(b)
    b_shuf["nodes"] = list(reversed(b_shuf["nodes"]))
    rep_shuf = cll.evaluate_conversion_loss_ledger(**b_shuf)
    assert rep_shuf["verdict"] == rep["verdict"]
    assert rep_shuf["denominator"] == rep["denominator"]
    assert rep_shuf["node_accounting"] == rep["node_accounting"]

    # Boundary-at-floor policy accepted.
    b_floor = copy.deepcopy(b)
    b_floor["policy"] = {"min_document_count": 1, "max_records": 10}
    assert cll.evaluate_conversion_loss_ledger(**b_floor)["verdict"] == "conversion_complete_verified"

    # Honest lossy_declared passes without ever reading faithful or seamless.
    b_loss = _faithful_bundle("cll-lossy")
    b_loss["documents"][0]["doc_status"] = "partial"
    b_loss["documents"][0]["nodes_out"] = 1
    b_loss["documents"][0]["dropped_count"] = 1
    b_loss["documents"][0]["round_trip_status"] = "diff_detected"
    b_loss["documents"][0]["round_trip_digest"] = DIG_B
    b_loss["documents"][0]["round_trip_payload"] = {"id": "Case-A", "name": "beta"}
    b_loss["documents"][0]["document_seal"] = cll.compute_document_seal(b_loss["documents"][0])
    b_loss["nodes"][1]["disposition"] = "dropped"
    b_loss["nodes"][1]["node_seal"] = cll.compute_node_seal(b_loss["nodes"][1])
    b_loss["loss_records"] = [
        cll.build_loss_record(
            loss_id="loss-1", audit_id="cll-lossy", document_id="doc-1", node_id="node-2",
            loss_class="comment", path="$.name", recorded_at_utc=T_1,
        )
    ]
    b_loss["dropped_nodes"] = [
        cll.build_dropped_record(
            dropped_id="drp-1", audit_id="cll-lossy", document_id="doc-1", node_id="node-2",
            path="$.name", loss_class="comment", reason_text="Comment dropped in XML export.", recorded_at_utc=T_1,
        )
    ]
    b_loss["round_trip_diffs"] = [
        cll.build_round_trip_diff_record(
            diff_id="rtd-1", audit_id="cll-lossy", document_id="doc-1", path="$.name",
            loss_class="comment", before_kind="str", after_kind="str", reason_text="Value changed on round-trip.",
            recorded_at_utc=T_1,
        )
    ]
    _rebind_inv(b_loss, zero_loss_expected=False)
    rep_loss = cll.evaluate_conversion_loss_ledger(**b_loss)
    assert rep_loss["verdict"] == "unknown_incomplete"  # partial doc stays honest unknown_incomplete
    assert rep_loss["faithful"] is False

    # Same lossy doc with doc_status='converted' reads lossy_declared (not faithful!).
    b_ld = copy.deepcopy(b_loss)
    b_ld["documents"][0]["doc_status"] = "converted"
    b_ld["documents"][0]["rationale_text"] = "Document doc-1 conversion verified and reconciled for declared format."
    b_ld["documents"][0]["document_seal"] = cll.compute_document_seal(b_ld["documents"][0])
    rep_ld = cll.evaluate_conversion_loss_ledger(**b_ld)
    assert rep_ld["verdict"] == "lossy_declared"
    assert rep_ld["faithful"] is False
    assert rep_ld["seamless_claim_valid"] is False


def test_missing_empty_null_and_label_only_inventory() -> None:
    # No input at all -> unknown_empty_documents (never fabricated pass).
    rep_empty = cll.evaluate_conversion_loss_ledger()
    assert rep_empty["verdict"] == "unknown_empty_documents"
    assert rep_empty["absence_claimable"] is False

    # Missing inventory -> unknown_incomplete.
    b = _faithful_bundle()
    b["inventory"] = None
    assert cll.evaluate_conversion_loss_ledger(**b)["verdict"] == "unknown_incomplete"

    # Empty loss set with claimed faithful/seamless and zero_loss_expected=False -> unknown_unverified_no_loss.
    b_nl = _faithful_bundle()
    _rebind_inv(b_nl, zero_loss_expected=False)
    rep_nl = cll.evaluate_conversion_loss_ledger(**b_nl, declared_label="seamless")
    assert rep_nl["verdict"] == "unknown_unverified_no_loss"

    # Label-only inventory (missing list) -> unknown_incomplete.
    b_lo = _faithful_bundle()
    inv_lo = copy.deepcopy(b_lo["inventory"])
    inv_lo["expected_loss_class_ids"] = None
    inv_lo["inventory_seal"] = cll.compute_inventory_seal(inv_lo)
    b_lo["inventory"] = inv_lo
    assert cll.evaluate_conversion_loss_ledger(**b_lo)["verdict"] == "unknown_incomplete"


def test_unsupported_non_stdlib_formats_and_unrepresentable_values() -> None:
    # YAML / HCL / KDL stay unknown_unsupported_format (never regex-parsed, never defaulted to JSON).
    for fmt in ("yaml", "YAML", "yml", "hcl", "kdl"):
        b = _faithful_bundle(f"cll-fmt-{fmt.lower()}")
        b["source_formats"][0]["format_name"] = fmt
        b["source_formats"][0]["format_seal"] = cll.compute_format_seal(b["source_formats"][0])
        b["documents"][0]["source_format"] = fmt
        b["documents"][0]["document_seal"] = cll.compute_document_seal(b["documents"][0])
        rep = cll.evaluate_conversion_loss_ledger(**b)
        assert rep["verdict"] == "unknown_unsupported_format", f"format {fmt} should be unknown"
        assert rep["faithful"] is False

    # Nested map to INI -> blocked_unrepresentable.
    b_ini = _faithful_bundle("cll-ini")
    b_ini["target_formats"][0]["format_name"] = "ini"
    b_ini["target_formats"][0]["format_seal"] = cll.compute_format_seal(b_ini["target_formats"][0])
    ini_payload = {"a": {"nested": "value"}}
    ini_dig = cll._payload_digest(ini_payload)
    b_ini["documents"][0]["target_format"] = "ini"
    b_ini["documents"][0]["source_digest"] = ini_dig
    b_ini["documents"][0]["target_digest"] = ini_dig
    b_ini["documents"][0]["round_trip_digest"] = ini_dig
    b_ini["documents"][0]["source_payload"] = ini_payload
    b_ini["documents"][0]["target_payload"] = ini_payload
    b_ini["documents"][0]["round_trip_payload"] = ini_payload
    b_ini["documents"][0]["document_seal"] = cll.compute_document_seal(b_ini["documents"][0])
    b_ini["nodes"][0]["path"] = "$.a"
    b_ini["nodes"][0]["node_type"] = "object"
    b_ini["nodes"][0]["source_digest"] = ini_dig
    b_ini["nodes"][0]["node_seal"] = cll.compute_node_seal(b_ini["nodes"][0])
    b_ini["nodes"][1]["path"] = "$.a.nested"
    b_ini["nodes"][1]["node_type"] = "str"
    b_ini["nodes"][1]["source_digest"] = ini_dig
    b_ini["nodes"][1]["node_seal"] = cll.compute_node_seal(b_ini["nodes"][1])
    assert cll.evaluate_conversion_loss_ledger(**b_ini)["verdict"] == "blocked_unrepresentable"

    # Non-string XML leaf -> blocked_unrepresentable.
    b_xml = _faithful_bundle("cll-xml-num")
    xml_payload = {"count": 42}
    xml_dig = cll._payload_digest(xml_payload)
    b_xml["documents"][0]["source_digest"] = xml_dig
    b_xml["documents"][0]["target_digest"] = xml_dig
    b_xml["documents"][0]["round_trip_digest"] = xml_dig
    b_xml["documents"][0]["source_payload"] = xml_payload
    b_xml["documents"][0]["target_payload"] = xml_payload
    b_xml["documents"][0]["round_trip_payload"] = xml_payload
    b_xml["documents"][0]["nodes_in"] = 1
    b_xml["documents"][0]["nodes_out"] = 1
    b_xml["documents"][0]["document_seal"] = cll.compute_document_seal(b_xml["documents"][0])
    b_xml["nodes"] = [
        cll.build_node_record(
            node_id="node-1", audit_id="cll-xml-num", document_id="doc-1", path="$.count",
            source_digest=xml_dig, node_type="int", disposition="preserved", recorded_at_utc=T_1,
        )
    ]
    _rebind_inv(b_xml)
    assert cll.evaluate_conversion_loss_ledger(**b_xml)["verdict"] == "blocked_unrepresentable"

    # TOML write target / null to TOML -> blocked_unrepresentable.
    b_toml = _faithful_bundle("cll-toml")
    b_toml["target_formats"][0]["format_name"] = "toml"
    b_toml["target_formats"][0]["format_seal"] = cll.compute_format_seal(b_toml["target_formats"][0])
    toml_payload = {"empty_val": None}
    toml_dig = cll._payload_digest(toml_payload)
    b_toml["documents"][0]["target_format"] = "toml"
    b_toml["documents"][0]["source_digest"] = toml_dig
    b_toml["documents"][0]["target_digest"] = toml_dig
    b_toml["documents"][0]["round_trip_digest"] = toml_dig
    b_toml["documents"][0]["source_payload"] = toml_payload
    b_toml["documents"][0]["target_payload"] = toml_payload
    b_toml["documents"][0]["round_trip_payload"] = toml_payload
    b_toml["documents"][0]["nodes_in"] = 1
    b_toml["documents"][0]["nodes_out"] = 1
    b_toml["documents"][0]["document_seal"] = cll.compute_document_seal(b_toml["documents"][0])
    b_toml["nodes"] = [
        cll.build_node_record(
            node_id="node-1", audit_id="cll-toml", document_id="doc-1", path="$.empty_val",
            source_digest=toml_dig, node_type="null", disposition="preserved", recorded_at_utc=T_1,
        )
    ]
    _rebind_inv(b_toml)
    assert cll.evaluate_conversion_loss_ledger(**b_toml)["verdict"] == "blocked_unrepresentable"

    # Silent coercion -> blocked_conversion_violation.
    b_sc = _faithful_bundle("cll-silent")
    b_sc["unrepresentable_records"] = [
        cll.build_unrepresentable_record(
            unrepresentable_id="unr-1", audit_id="cll-silent", document_id="doc-1", path="$.a",
            kind="nested_map_to_ini", target_format="ini", disposition="silent_coercion",
            silent_coercion=True, reason_text="Stringified nested map silently.", recorded_at_utc=T_1,
        )
    ]
    _rebind_inv(b_sc)
    rep_sc = cll.evaluate_conversion_loss_ledger(**b_sc)
    assert rep_sc["verdict"] == "blocked_conversion_violation"
    assert "silent_coercion_refused" in rep_sc["refusals"]


def test_label_trust_round_trip_and_denominator_abuse() -> None:
    # Seamless / lossless label contradicted by loss -> blocked_conversion_violation.
    b = _faithful_bundle("cll-seam")
    b["loss_records"] = [
        cll.build_loss_record(
            loss_id="loss-1", audit_id="cll-seam", document_id="doc-1", node_id="node-1",
            loss_class="order", path="$.id", recorded_at_utc=T_1,
        )
    ]
    _rebind_inv(b)
    for lbl in ("seamless", "SEAMLESS!", "loss_less", "Zero-Loss", "faithful"):
        rep = cll.evaluate_conversion_loss_ledger(**b, declared_label=lbl)
        assert rep["verdict"] == "blocked_conversion_violation"
        assert "seamless_label_contradicted_refused" in rep["refusals"]

    # Round-trip equality claimed from one-way success -> blocked_conversion_violation.
    b_ow = _faithful_bundle("cll-oneway")
    b_ow["documents"][0]["round_trip_claimed"] = False
    b_ow["documents"][0]["round_trip_status"] = "equal"
    b_ow["documents"][0]["round_trip_digest"] = None
    b_ow["documents"][0]["document_seal"] = cll.compute_document_seal(b_ow["documents"][0])
    assert "round_trip_inferred_from_one_way_refused" in cll.evaluate_conversion_loss_ledger(**b_ow)["refusals"]

    # Round-trip digest contradiction -> blocked.
    b_rtd = _faithful_bundle("cll-rtd")
    b_rtd["documents"][0]["round_trip_digest"] = DIG_B
    b_rtd["documents"][0]["document_seal"] = cll.compute_document_seal(b_rtd["documents"][0])
    assert "round_trip_digest_contradiction_refused" in cll.evaluate_conversion_loss_ledger(**b_rtd)["refusals"]

    # Unaccounted node -> never faithful.
    b_un = _faithful_bundle("cll-unacc")
    b_un["documents"][0]["nodes_in"] = 5
    b_un["documents"][0]["document_seal"] = cll.compute_document_seal(b_un["documents"][0])
    assert cll.evaluate_conversion_loss_ledger(**b_un)["verdict"] == "unknown_incomplete"

    # Subset claimed as whole/fleet (concatenated synonym) -> unknown_incomplete.
    b_sub = _faithful_bundle("cll-sub")
    assert cll.evaluate_conversion_loss_ledger(**b_sub, declared_scope="wholefleet")["verdict"] == "unknown_incomplete"

    # Duplicate node inflating coverage -> blocked.
    b_dup = _faithful_bundle("cll-dup")
    b_dup["nodes"].append(copy.deepcopy(b_dup["nodes"][0]))
    assert "duplicate_nodes_refused" in cll.evaluate_conversion_loss_ledger(**b_dup)["refusals"]

    # Dropping a loss class from inventory weakens accounting -> blocked.
    b_wk = _faithful_bundle("cll-wk")
    _rebind_inv(b_wk, zero_loss_expected=True, loss_classes=cll.LOSS_CLASSES[:-1])
    assert "inventory_loss_class_weakening_refused" in cll.evaluate_conversion_loss_ledger(**b_wk)["refusals"]


def test_type_coercion_policy_flips_forgery_and_kg_export() -> None:
    b = _faithful_bundle()
    # String-bool / bool-as-int / NaN / Infinity / negative / zero / huge bounds.
    for bad_pol in (
        {"require_seals": "false"},
        {"min_document_count": True},
        {"min_document_count": 0},
        {"min_document_count": -1},
        {"min_document_count": 10**400},
        {"max_records": math.nan},
        {"max_records": math.inf},
        {"allow_seamless_label_override": True},
        {"skip_loss_accounting": True},
        {"trust_supplied_counts": True},
        {"allow_regex_non_stdlib_parse": True},
        {"unknown_bypass_key": True},
    ):
        with pytest.raises(cll.ConversionLossLedgerFailure):
            cll.evaluate_conversion_loss_ledger(**b, policy=bad_pol)

    # Forged / re-sealed report rejected by verify_report_seal and export_cll_kg_triples.
    rep = cll.evaluate_conversion_loss_ledger(**b)
    forged = copy.deepcopy(rep)
    forged["denominator"]["document_count"] = 999
    with pytest.raises(cll.ConversionLossLedgerFailure):
        cll.export_cll_kg_triples(forged, source_kwargs=b)

    resealed = copy.deepcopy(forged)
    resealed["report_seal"] = cll.compute_report_seal(resealed)
    with pytest.raises(cll.ConversionLossLedgerFailure):
        cll.export_cll_kg_triples(resealed, source_kwargs=b)

    # Missing seal raises ConversionLossLedgerFailure (never raw KeyError).
    noseal = copy.deepcopy(rep)
    del noseal["report_seal"]
    with pytest.raises(cll.ConversionLossLedgerFailure):
        cll.export_cll_kg_triples(noseal)

    # Seal-only no-source export NEVER projects conversion_complete_verified!
    kg_ns = cll.export_cll_kg_triples(rep)
    v_trip = [t["object"] for t in kg_ns["triples"] if t["predicate"] == "cll_verdict"]
    assert v_trip == ["unknown_unverified_no_source"]
    assert kg_ns["absence_claimable"] is False

    # Cross-audit replay refused.
    b_rep = _faithful_bundle("cll-replay")
    b_rep["nodes"][0]["audit_id"] = "cll-other-audit"
    b_rep["nodes"][0]["node_seal"] = cll.compute_node_seal(b_rep["nodes"][0])
    assert "cross_audit_replay_refused" in cll.evaluate_conversion_loss_ledger(**b_rep)["refusals"]


def test_metamorphic_polarity_and_shared_record_binding_guard() -> None:
    # Meaning-preserving case/whitespace in format name preserves verdict.
    b_mp = _faithful_bundle("cll-mp")
    b_mp["source_formats"][0]["format_name"] = "  JSON  "
    b_mp["source_formats"][0]["format_seal"] = cll.compute_format_seal(b_mp["source_formats"][0])
    b_mp["documents"][0]["source_format"] = " JSON "
    b_mp["documents"][0]["document_seal"] = cll.compute_document_seal(b_mp["documents"][0])
    assert cll.evaluate_conversion_loss_ledger(**b_mp)["verdict"] == "conversion_complete_verified"

    # Substituted identity ("Quantum Banana") fails closed via shared record-binding guard.
    b_id = _faithful_bundle("cll-idsub")
    b_id["documents"][0]["label"] = "Quantum Banana"
    b_id["documents"][0]["document_seal"] = cll.compute_document_seal(b_id["documents"][0])
    assert cll.evaluate_conversion_loss_ledger(**b_id)["verdict"] != "conversion_complete_verified"

    # Held-out privatives & hedges in rationale_text never complete.
    for word in ("orphaned", "stranded", "vetoed", "cancelled", "possibly", "tentatively"):
        b_p = _faithful_bundle("cll-pol")
        b_p["documents"][0]["rationale_text"] = f"Document doc-1 conversion is {word} for declared format."
        b_p["documents"][0]["document_seal"] = cll.compute_document_seal(b_p["documents"][0])
        assert cll.evaluate_conversion_loss_ledger(**b_p)["verdict"] != "conversion_complete_verified", word

    # Plain negated rationale blocks cleanly.
    b_neg = _faithful_bundle("cll-neg")
    b_neg["documents"][0]["rationale_text"] = "Document doc-1 conversion is not verified for declared format."
    b_neg["documents"][0]["document_seal"] = cll.compute_document_seal(b_neg["documents"][0])
    assert cll.evaluate_conversion_loss_ledger(**b_neg)["verdict"] == "blocked_conversion_violation"


def test_dasel2_item0_target_payload_node_binding_seamless_and_ipv6_redaction() -> None:
    # 1) Mutated target_payload resealed (with or without matching target_digest) never reads faithful complete.
    b_tp = _faithful_bundle("cll-tp-mut")
    b_tp["documents"][0]["target_payload"] = {"id": "Case-A", "name": "tampered"}
    b_tp["documents"][0]["document_seal"] = cll.compute_document_seal(b_tp["documents"][0])
    rep_tp = cll.evaluate_conversion_loss_ledger(**b_tp)
    assert rep_tp["verdict"] != "conversion_complete_verified"
    assert rep_tp["faithful"] is False

    b_tp2 = _faithful_bundle("cll-tp-mut2")
    mut_p = {"id": "Case-A", "name": "tampered"}
    b_tp2["documents"][0]["target_payload"] = mut_p
    b_tp2["documents"][0]["target_digest"] = cll._payload_digest(mut_p)
    b_tp2["documents"][0]["document_seal"] = cll.compute_document_seal(b_tp2["documents"][0])
    rep_tp2 = cll.evaluate_conversion_loss_ledger(**b_tp2)
    assert rep_tp2["verdict"] != "conversion_complete_verified"
    assert "target_payload_diff_unaccounted_refused" in rep_tp2["refusals"]

    # 2) Node unrelated path -> never faithful complete.
    b_np = _faithful_bundle("cll-node-path")
    b_np["nodes"][0]["path"] = "$.unrelated_ghost"
    b_np["nodes"][0]["node_seal"] = cll.compute_node_seal(b_np["nodes"][0])
    rep_np = cll.evaluate_conversion_loss_ledger(**b_np)
    assert rep_np["verdict"] != "conversion_complete_verified"
    assert "node_path_not_in_source_refused" in rep_np["refusals"]

    # 3) Node wrong type -> never faithful complete.
    b_nt = _faithful_bundle("cll-node-type")
    b_nt["nodes"][0]["node_type"] = "int"
    b_nt["nodes"][0]["node_seal"] = cll.compute_node_seal(b_nt["nodes"][0])
    rep_nt = cll.evaluate_conversion_loss_ledger(**b_nt)
    assert rep_nt["verdict"] != "conversion_complete_verified"
    assert "node_type_mismatch_refused" in rep_nt["refusals"]

    # 4) Node dropped disposition with no loss record -> never faithful complete.
    b_nd = _faithful_bundle("cll-node-drop")
    b_nd["nodes"][1]["disposition"] = "dropped"
    b_nd["nodes"][1]["node_seal"] = cll.compute_node_seal(b_nd["nodes"][1])
    rep_nd = cll.evaluate_conversion_loss_ledger(**b_nd)
    assert rep_nd["verdict"] != "conversion_complete_verified"
    assert "dropped_node_missing_loss_record" in rep_nd["reasons"]

    # 5) Minor: 'seamless' label on otherwise faithful complete must not stand uncontradicted.
    b_sm = _faithful_bundle("cll-seamless-clean")
    rep_sm = cll.evaluate_conversion_loss_ledger(**b_sm, declared_label="seamless")
    assert rep_sm["verdict"] != "conversion_complete_verified"
    assert rep_sm["seamless_claim_valid"] is False
    assert "favourable_label_cannot_stand_uncontradicted" in rep_sm["contradictions"]

    # 6) Minor: IPv6 / bracketed IPv6 / localhost:port / hostname declared_label redacted, never echoed.
    for ident in ("2001:db8::1", "[2001:db8::1]:8443", "localhost:8080", "prod-db.internal"):
        b_id = _faithful_bundle("cll-ident-lbl")
        rep_id = cll.evaluate_conversion_loss_ledger(**b_id, declared_label=ident)
        assert rep_id["verdict"] != "conversion_complete_verified", ident
        assert ident not in str(rep_id), f"raw identifier leaked: {ident}"
        assert rep_id["declared_label"] == "[REDACTED_IDENTIFIER_LABEL]"
