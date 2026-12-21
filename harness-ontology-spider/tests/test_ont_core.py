"""Tests for pure-stdlib _tools/ont_core and ont_cli.py including .dialog, Laya entropy, SHACL-AF & PROV-O."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from ont_core import (
    TargetFailure,
    build_provo_named_graphs,
    export_dialog_facts,
    filter_triples_shacl_af,
    inspect_ont_bundle,
    load_facts_file,
    normalize_bitemporal_facts,
    rank_attribute_entropy,
    render_system_map_markdown,
    rerank_mmr,
    rerank_rrf,
    run_dialog_queries,
    run_ont_pipeline,
    score_laya_decision,
    verify_grounded_answer,
)


def test_dialog_cycle_safe_shortest_path_and_negation() -> None:
    facts = load_facts_file(HARNESS_ROOT / "fixtures" / "vault_facts.dialog")
    assert len(facts) == 4
    assert "triple('urn:entity:acme_corp'" in export_dialog_facts(facts)

    res = run_dialog_queries(
        facts,
        start_node="urn:entity:acme_corp",
        target_node="urn:asn:64512",
        required_predicate="owns_domain",
        max_depth=6,
    )
    dlg = res["facets"]["dialog_reasoning"]["data"]
    assert dlg["cycles_detected"] >= 1
    assert len(dlg["shortest_path"]) == 3
    assert "urn:asn:64512" in dlg["closed_world_negation"]["missing_entities"]


def test_dialog_assert_dsl_syntax_and_source_provenance(tmp_path: Path) -> None:
    dsl = (
        "dialog urn:ontology:test-stack\n"
        "# comment\n"
        "assert person subclass_of actor\n"
        'entity stk_alpha [label="Alpha Org", node_type="company"]\n'
        "assert stk_alpha instance_of company\n"
        'assert stk_actor_a employed stk_actor_b [description="Staff", source="https://example.org/bio", edge_type="role"]\n'
        "assert stk_actor_b appointed_to stk_agency_1\n"
    )
    dlg_file = tmp_path / "sample.dialog"
    dlg_file.write_text(dsl, encoding="utf-8")
    facts = load_facts_file(dlg_file)
    assert len(facts) == 4
    emp = next(f for f in facts if f["subject"] == "stk_actor_a")
    assert emp["predicate"] == "employed"
    assert emp["object"] == "stk_actor_b"
    assert emp["provenance"] == "https://example.org/bio"

    res = run_dialog_queries(facts, start_node="stk_actor_a", target_node="stk_agency_1", max_depth=4)
    path = res["facets"]["dialog_reasoning"]["data"]["shortest_path"]
    assert path is not None and len(path) == 2
    assert [step["to"] for step in path] == ["stk_actor_b", "stk_agency_1"]


def test_undirected_query_and_bridge_aliases_cli(tmp_path: Path) -> None:
    osint_kg = {
        "schema": "osint_core.kg_triples/1",
        "triples": [
            {"subject": "case:C1", "predicate": "tracks_entity", "object": "person:Subject-1", "provenance": "ev:1", "inferred": False},
            {"subject": "case:C2", "predicate": "tracks_entity", "object": "person:Subject-1", "provenance": "ev:2", "inferred": False},
        ],
    }
    osint_p = tmp_path / "osint.json"
    osint_p.write_text(json.dumps(osint_kg), encoding="utf-8")

    dlg_p = tmp_path / "stack.dialog"
    dlg_p.write_text(
        'entity stk_subject_1 [label="Subject-1"]\n'
        "assert stk_subject_1 founded stk_acme_labs\n",
        encoding="utf-8",
    )

    # Directed query cannot cross case:C1 -> person:Subject-1 -> ^tracks_entity -> case:C2
    osint_facts = load_facts_file(osint_p)
    assert run_dialog_queries(osint_facts, start_node="case:C1", target_node="case:C2")["facets"]["dialog_reasoning"]["data"]["shortest_path"] is None
    undir = run_dialog_queries(osint_facts, start_node="case:C1", target_node="case:C2", undirected=True)["facets"]["dialog_reasoning"]["data"]
    assert undir["undirected"] is True
    assert undir["shortest_path"] == [
        {"from": "case:C1", "predicate": "tracks_entity", "to": "person:Subject-1"},
        {"from": "person:Subject-1", "predicate": "^tracks_entity", "to": "case:C2"},
    ]

    # CLI bridge-aliases connects person:Subject-1 <-> stk_subject_1 across files, enabling C1 -> stk_acme_labs
    cli = HARNESS_ROOT / ".agents" / "skills" / "ontology-spider" / "scripts" / "ont_cli.py"
    bridged_p = tmp_path / "bridged.json"
    proc_b = subprocess.run(
        [sys.executable, str(cli), "bridge-aliases", str(osint_p), str(dlg_p), "--include-facts", "-o", str(bridged_p)],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc_b.returncode == 0, proc_b.stderr
    bridged = json.loads(bridged_p.read_text(encoding="utf-8"))
    assert any(t["predicate"] == "same_as" and t["inferred"] is True for t in bridged["triples"])

    proc_q = subprocess.run(
        [sys.executable, str(cli), "query-dialog", str(bridged_p), "--undirected", "--start", "case:C1", "--target", "stk_acme_labs"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc_q.returncode == 0, proc_q.stderr
    q_data = json.loads(proc_q.stdout)["facets"]["dialog_reasoning"]["data"]
    assert q_data["shortest_path"] is not None
    assert q_data["shortest_path"][-1]["to"] == "stk_acme_labs"

    # --fact-only excludes schema taxonomy shortcuts (instance_of) and --observed-only excludes inferred bridges
    schema_shortcut = tmp_path / "schema_vs_fact.dialog"
    schema_shortcut.write_text(
        "assert a instance_of program\n"
        "assert b instance_of program\n"
        "assert a employed mid1\n"
        "assert mid1 advised mid2\n"
        "assert mid2 founded b\n",
        encoding="utf-8",
    )
    sc_facts = load_facts_file(schema_shortcut)
    with_schema = run_dialog_queries(sc_facts, start_node="a", target_node="b", undirected=True)["facets"]["dialog_reasoning"]["data"]
    assert [s["to"] for s in with_schema["shortest_path"]] == ["program", "b"]

    proc_fo = subprocess.run(
        [sys.executable, str(cli), "query-dialog", str(schema_shortcut), "--undirected", "--fact-only", "--start", "a", "--target", "b"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc_fo.returncode == 0, proc_fo.stderr
    fo_data = json.loads(proc_fo.stdout)["facets"]["dialog_reasoning"]["data"]
    assert [s["to"] for s in fo_data["shortest_path"]] == ["mid1", "mid2", "b"]

    proc_obs = subprocess.run(
        [sys.executable, str(cli), "query-dialog", str(bridged_p), "--undirected", "--observed-only", "--start", "case:C1", "--target", "stk_acme_labs"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc_obs.returncode == 0, proc_obs.stderr
    assert json.loads(proc_obs.stdout)["facets"]["dialog_reasoning"]["data"]["shortest_path"] is None


def test_laya_entropy_and_decision_scoring() -> None:
    rec_data = json.loads((HARNESS_ROOT / "fixtures" / "entropy_records.json").read_text(encoding="utf-8"))
    ent = rank_attribute_entropy(rec_data["records"], target_attr="isnad_tier")
    rankings = ent["facets"]["attribute_entropy"]["data"]["rankings"]
    assert rankings[0]["attribute"] == "source_kind"
    assert rankings[0]["information_gain_bits"] > 0.5

    dec = score_laya_decision(["a", "b", "c"], [5.0, 1.0, 0.0], temperature=0.0)
    d_data = dec["facets"]["laya_decision"]["data"]
    assert d_data["temperature_clamped"] is True
    assert d_data["selected_option"] == "a"
    assert d_data["confidence"] > 0.9


def test_shacl_provo_and_bitemporal_reranking() -> None:
    facts = load_facts_file(HARNESS_ROOT / "fixtures" / "extra_triples.json")
    shacl = filter_triples_shacl_af(facts, [{"effect": "deny", "prefix": "urn:internal:"}], open_mode=True)
    s_data = shacl["facets"]["shacl_af_filter"]["data"]
    assert s_data["allowed_count"] == 2
    assert s_data["blocked_count"] == 1

    provo = build_provo_named_graphs(facts, question_id="Q-TEST")
    p_data = provo["facets"]["provo_named_graphs"]["data"]
    assert p_data["observed_count"] == 1
    assert p_data["inferred_count"] == 2

    temp = normalize_bitemporal_facts(facts, reference_time="2026-12-04T00:00:00Z", contradicted_ids={"fact-0003"})
    t_data = temp["facets"]["bitemporal_lifecycle"]["data"]
    assert t_data["clamped_count"] == 1  # 2027-01-01 clamped to reference_time
    assert t_data["invalidated_count"] == 1

    rrf = rerank_rrf([["d1", "d2"], ["d2", "d3"]], top_k=2)
    assert rrf[0]["id"] == "d2"
    mmr = rerank_mmr({"d1": 0.9, "d2": 0.85, "d3": 0.8}, {"d1": {"a", "b"}, "d2": {"a", "b"}, "d3": {"x", "y"}}, mmr_lambda=0.5, top_k=2)
    assert [m["id"] for m in mmr] == ["d1", "d3"]


def test_bundle_tamper_kg_export_and_pipeline_cli() -> None:
    report = run_ont_pipeline(HARNESS_ROOT / "fixtures" / "ont_manifest.json")
    assert report["case_id"] == "ONT-DEMO-001"
    assert report["shacl_summary"]["blocked_count"] == 1
    assert report["kg_triples"]["schema"] == "ont_core.kg_triples/1"
    assert report["kg_triples_count"] >= 5
    assert "ONT-DEMO-001" in render_system_map_markdown(report)

    info = inspect_ont_bundle(report["bundle"], verify=True)
    assert info["envelope_count"] == 6

    report["bundle"]["envelopes"][0]["artifact"]["path"] = "tampered"
    with pytest.raises(TargetFailure):
        inspect_ont_bundle(report["bundle"], verify=True)

    cli = HARNESS_ROOT / ".agents" / "skills" / "ontology-spider" / "scripts" / "ont_cli.py"
    proc = subprocess.run(
        [sys.executable, str(cli), "run-pipeline", str(HARNESS_ROOT / "fixtures" / "ont_manifest.json"), "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["case_id"] == "ONT-DEMO-001"


def test_certified_ontology_audit_and_check_answerable(tmp_path: Path) -> None:
    mvo_path = HARNESS_ROOT / "fixtures" / "acme_mvo_ontology.json"
    mvo = json.loads(mvo_path.read_text(encoding="utf-8"))

    from ont_core import audit_certified_ontology, check_answerable

    audit_ok = audit_certified_ontology(
        mvo,
        observed_columns={
            "acme_billing": ["account_alias", "failed_payments"],
            "acme_contract": ["entity", "renewal_notice_days"],
            "acme_crm": ["account_id", "legal_name", "plan"],
        },
        source_label=str(mvo_path),
    )["facets"]["certified_ontology"]["data"]
    assert audit_ok["valid"] is True
    assert audit_ok["metric_count"] == 3
    assert audit_ok["drifted_fields"] == []

    # Catch missing owner, conflicting duplicate definitions, and schema drift
    bad_spec = {
        "objects": ["Customer"],
        "certified_metrics": [
            {"term": "active_customer", "definition": "Signed master contract", "owner": "", "source_of_truth": "crm", "required_fields": ["crm.missing_col"]},
            {"term": "active customer", "definition": "First invoice paid", "owner": "finance", "source_of_truth": "billing"},
        ],
    }
    audit_bad = audit_certified_ontology(bad_spec, observed_columns={"crm": ["legal_name"]})["facets"]["certified_ontology"]["data"]
    assert audit_bad["valid"] is False
    assert "active_customer" in audit_bad["owner_gaps"]
    assert "active_customer" in audit_bad["duplicate_conflicts"]
    assert "crm.missing_col" in audit_bad["drifted_fields"]

    ans_ok = check_answerable(
        "which enterprise accounts have failed_payment_count and renewal_notice_days",
        mvo,
    )["facets"]["answerable_gate"]["data"]
    assert ans_ok["answerable"] is True
    assert ans_ok["verdict"] == "ANSWERABLE"
    assert set(["failed_payment_count", "renewal_notice_days", "active_enterprise_account"]).issubset(ans_ok["matched_certified_terms"])

    ans_bad = check_answerable("what is our return on ad spend", mvo)["facets"]["answerable_gate"]["data"]
    assert ans_bad["answerable"] is False
    assert ans_bad["verdict"] == "UNANSWERABLE_REFUSE"
    assert "return on ad spend" in ans_bad["missing_terms"]

    # CLI subprocess verification
    cli = HARNESS_ROOT / ".agents" / "skills" / "ontology-spider" / "scripts" / "ont_cli.py"
    p_audit = subprocess.run(
        [sys.executable, str(cli), "audit-ontology", str(mvo_path)],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_audit.returncode == 0, p_audit.stderr
    assert json.loads(p_audit.stdout)["facets"]["certified_ontology"]["data"]["valid"] is True

    p_refuse = subprocess.run(
        [
            sys.executable,
            str(cli),
            "check-answerable",
            str(mvo_path),
            "--question",
            "what is our return on ad spend",
            "--require-term",
            "ad_spend",
        ],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_refuse.returncode == 0, p_refuse.stderr
    gate_data = json.loads(p_refuse.stdout)["facets"]["answerable_gate"]["data"]
    assert gate_data["verdict"] == "UNANSWERABLE_REFUSE"
    assert "ad_spend" in gate_data["missing_terms"]

    p_prop = subprocess.run(
        [
            sys.executable,
            str(cli),
            "check-answerable",
            str(mvo_path),
            "--question",
            "which enterprise accounts have failed_payment_count and renewal_notice_days",
            "--propose-action",
            "flag_failed_payment",
            "--caller",
            "ontology-agent",
            "--caller-perm",
            "billing:flag",
            "--action-params-json",
            '{"account_id":"acct_42","failed_payments":2}',
        ],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p_prop.returncode == 0, p_prop.stderr
    prop = json.loads(p_prop.stdout)["facets"]["answerable_gate"]["data"]["action_proposal"]
    assert prop["schema"] == "ont_core.action_proposal/1"
    assert prop["answerable_verdict"] == "ANSWERABLE"


def test_verify_grounded_answer_and_fanout_gate(tmp_path: Path) -> None:
    rows = [{"account": "Acme", "arr": 125000}, {"account": "Beta", "arr": 75000}]

    # 1. Grounded answer (125000 + ratio 62.5% supported by rows)
    ok = verify_grounded_answer(
        "Acme accounts for 125000 (62.5%) of the 200000 total across 2026.",
        rows,
        sql="SELECT account, arr FROM accounts",
    )["facets"]["answer_grounding"]["data"]
    assert ok["verdict"] == "GROUNDED"
    assert ok["grounded"] is True

    # 2. Fabricated number triggers NEEDS_REVISION + deterministic row fallback
    bad_num = verify_grounded_answer(
        "Revenue reached 999999 last quarter.",
        rows,
        sql="SELECT account, arr FROM accounts",
    )["facets"]["answer_grounding"]["data"]
    assert bad_num["verdict"] == "NEEDS_REVISION"
    assert 999999.0 in bad_num["ungrounded_numbers"]
    assert len(bad_num["deterministic_row_summary"]) == 2

    # 3. Join fanout under aggregation triggers FANOUT_RISK
    fanout = verify_grounded_answer(
        "Total ARR is 200000.",
        rows,
        sql="SELECT SUM(arr) FROM accounts JOIN invoices ON accounts.id = invoices.account_id",
        join_key_stats=[{"table": "invoices", "column": "account_id", "distinct_ratio": 0.42}],
    )["facets"]["answer_grounding"]["data"]
    assert fanout["verdict"] == "FANOUT_RISK"
    assert fanout["fanout_risks"]

    # 4. Truncation completeness claim & recommended->committed violation
    trunc = verify_grounded_answer(
        "This complete list covers every customer at 125000.",
        rows,
        truncated=True,
    )["facets"]["answer_grounding"]["data"]
    assert trunc["verdict"] == "NEEDS_REVISION"
    assert trunc["truncation_overclaim"] is True

    epistemic = verify_grounded_answer(
        "The refund action was already executed in production for 125000.",
        rows,
        evidence_state="recommended",
    )["facets"]["answer_grounding"]["data"]
    assert epistemic["verdict"] == "NEEDS_REVISION"
    assert epistemic["epistemic_state_violation"] is True

    # 5. CLI subprocess test for verify-answer
    cli = HARNESS_ROOT / ".agents" / "skills" / "ontology-spider" / "scripts" / "ont_cli.py"
    payload = tmp_path / "answer_payload.json"
    payload.write_text(
        json.dumps({"answer_text": "Total is 200000 with Acme at 125000.", "rows": rows}),
        encoding="utf-8",
    )
    p_va = subprocess.run(
        [sys.executable, str(cli), "verify-answer", str(payload)],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert p_va.returncode == 0, p_va.stderr
    assert json.loads(p_va.stdout)["facets"]["answer_grounding"]["data"]["verdict"] == "GROUNDED"


def test_alias_bridge_ambiguity_type_generic_and_suffix_guards(tmp_path: Path) -> None:
    from ont_core.dialog_reasoner import build_alias_bridge

    f1 = tmp_path / "source_a.json"
    f2 = tmp_path / "source_b.json"

    # 1. Ambiguous shared surname -> NO same_as
    f1.write_text(json.dumps({"triples": [{"subject": "case:A", "predicate": "mentions", "object": "person:Mercer"}]}), encoding="utf-8")
    f2.write_text(json.dumps({"triples": [
        {"subject": "case:B", "predicate": "mentions", "object": "person:Elena Mercer"},
        {"subject": "case:B", "predicate": "mentions", "object": "person:David Mercer"},
    ]}), encoding="utf-8")
    res_ambig = build_alias_bridge([f1, f2])
    assert res_ambig["bridge_count"] == 0

    # 2. Ambiguous shared org token & generic tokens -> NO same_as
    f1.write_text(json.dumps({"triples": [
        {"subject": "case:A", "predicate": "mentions", "object": "org:Meridian"},
        {"subject": "case:A", "predicate": "mentions", "object": "org:National Foundation"},
    ]}), encoding="utf-8")
    f2.write_text(json.dumps({"triples": [
        {"subject": "case:B", "predicate": "mentions", "object": "org:Meridian Foundation"},
        {"subject": "case:B", "predicate": "mentions", "object": "org:Meridian Action"},
        {"subject": "case:B", "predicate": "mentions", "object": "org:Washington National Institute"},
    ]}), encoding="utf-8")
    res_org = build_alias_bridge([f1, f2])
    assert res_org["bridge_count"] == 0

    # 3. Entity type incompatibility (even exact label) -> NO same_as
    f1.write_text(json.dumps({"triples": [{"subject": "case:A", "predicate": "mentions", "object": "person:Atlas Group"}]}), encoding="utf-8")
    f2.write_text(json.dumps({"triples": [{"subject": "case:B", "predicate": "mentions", "object": "org:Atlas Group"}]}), encoding="utf-8")
    res_type = build_alias_bridge([f1, f2])
    assert res_type["bridge_count"] == 0

    # 4. Generational suffixes distinguish individuals -> NO same_as
    f1.write_text(json.dumps({"triples": [{"subject": "case:A", "predicate": "mentions", "object": "person:Arthur Vance Jr"}]}), encoding="utf-8")
    f2.write_text(json.dumps({"triples": [
        {"subject": "case:B", "predicate": "mentions", "object": "person:Arthur Vance Sr"},
        {"subject": "case:B", "predicate": "mentions", "object": "person:Arthur Vance"},
    ]}), encoding="utf-8")
    res_suf = build_alias_bridge([f1, f2])
    assert res_suf["bridge_count"] == 0

    # 5. Unambiguous multi-token short-form / full-form pair -> bridges cleanly
    f1.write_text(json.dumps({"triples": [{"subject": "case:A", "predicate": "mentions", "object": "person:Elena Mercer"}]}), encoding="utf-8")
    f2.write_text(json.dumps({"triples": [{"subject": "case:B", "predicate": "mentions", "object": "person:Elena Marie Mercer"}]}), encoding="utf-8")
    res_ok = build_alias_bridge([f1, f2])
    assert res_ok["bridge_count"] == 1
    assert res_ok["triples"][0]["match_kind"] == "token_containment"
    assert res_ok["triples"][0]["confidence"] == 0.65

    # 6. Ambiguous multi-token containment (1 short -> 2 long candidates) -> NO same_as, recorded in ambiguous_aliases
    f1.write_text(json.dumps({"triples": [{"subject": "case:A", "predicate": "mentions", "object": "person:Elena Mercer"}]}), encoding="utf-8")
    f2.write_text(json.dumps({"triples": [
        {"subject": "case:B", "predicate": "mentions", "object": "person:Elena Marie Mercer"},
        {"subject": "case:B", "predicate": "mentions", "object": "person:Elena Rose Mercer"},
    ]}), encoding="utf-8")
    res_multi = build_alias_bridge([f1, f2])
    assert res_multi["bridge_count"] == 0
    assert res_multi["ambiguous_count"] == 1
    assert res_multi["ambiguous_aliases"][0]["reason"] == "ambiguous_token_containment"


def test_nickname_table_single_token_gates(tmp_path: Path) -> None:
    from ont_core.dialog_reasoner import build_alias_bridge

    f1 = tmp_path / "src1.json"
    f2 = tmp_path / "src2.json"
    nick_file = tmp_path / "nicks.json"
    nick_file.write_text(
        json.dumps({"schema": "ont_core.nickname_table/1", "mappings": {"alexander": ["alex"]}}),
        encoding="utf-8",
    )

    # 1. Default shipped table is empty (no guessed entries)
    shipped = Path(__file__).resolve().parents[1] / "_tools" / "ont_core" / "nickname_table.json"
    shipped_data = json.loads(shipped.read_text(encoding="utf-8"))
    assert shipped_data["mappings"] == {}

    # 2. Without second-predicate overlap -> refused
    f1.write_text(json.dumps({"triples": [{"subject": "case:A", "predicate": "tracks_entity", "object": "person:Alex"}]}), encoding="utf-8")
    f2.write_text(json.dumps({"triples": [{"subject": "case:B", "predicate": "tracks_entity", "object": "person:Alexander Mercer"}]}), encoding="utf-8")
    res_no_ctx = build_alias_bridge([f1, f2], nickname_table_path=nick_file)
    assert res_no_ctx["bridge_count"] == 0

    # 3. With shared second predicate + strict uniqueness + compatible type -> bridges at confidence < 0.65
    f1.write_text(json.dumps({"triples": [
        {"subject": "person:Alex", "predicate": "has_role", "object": "analyst"},
    ]}), encoding="utf-8")
    f2.write_text(json.dumps({"triples": [
        {"subject": "person:Alexander Mercer", "predicate": "has_role", "object": "analyst"},
    ]}), encoding="utf-8")
    res_ok = build_alias_bridge([f1, f2], nickname_table_path=nick_file)
    assert res_ok["bridge_count"] == 1
    tr = res_ok["triples"][0]
    assert tr["match_kind"] == "nickname_table"
    assert tr["confidence"] < 0.65

    # 4. Ambiguous nickname (2 candidates share the second predicate) -> NOT bridged, recorded in ambiguous_aliases
    f2.write_text(json.dumps({"triples": [
        {"subject": "person:Alexander Mercer", "predicate": "has_role", "object": "analyst"},
        {"subject": "person:Alexander Stone", "predicate": "has_role", "object": "analyst"},
    ]}), encoding="utf-8")
    res_ambig = build_alias_bridge([f1, f2], nickname_table_path=nick_file)
    assert res_ambig["bridge_count"] == 0
    assert res_ambig["ambiguous_count"] == 1
    assert res_ambig["ambiguous_aliases"][0]["reason"] == "ambiguous_nickname_match"

    # 5. Incompatible type (person vs org) -> refused
    f2.write_text(json.dumps({"triples": [
        {"subject": "org:Alexander Mercer", "predicate": "has_role", "object": "analyst"},
    ]}), encoding="utf-8")
    res_type = build_alias_bridge([f1, f2], nickname_table_path=nick_file)
    assert res_type["bridge_count"] == 0


