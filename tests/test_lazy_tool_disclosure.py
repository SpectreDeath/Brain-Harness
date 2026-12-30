"""Tests for PiRoam #8: lazy code-mode tool disclosure and doc-before-use drift core."""

from __future__ import annotations

import base64
import copy
from pathlib import Path
import sys
from typing import Any

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from _compose import lazy_tool_disclosure as ltd  # noqa: E402

AS_OF = "2026-12-30T12:00:00Z"
T_DESC = "2026-12-30T10:00:00Z"
T_DOC_READ = "2026-12-30T10:15:00Z"
T_USE = "2026-12-30T10:30:00Z"
T_REC = "2026-12-30T11:55:00Z"

DIG_SCHEMA_1 = ltd.compute_digest("schema-tool-1-v1")
DIG_RET_1 = ltd.compute_digest("return-tool-1-v1")
DIG_SCHEMA_2 = ltd.compute_digest("schema-tool-2-v1")
DIG_RET_2 = ltd.compute_digest("return-tool-2-v1")
DIG_DOC_1 = ltd.compute_digest("doc-plugin-a-v1")


def _seal(obj: dict[str, Any], fn, key: str) -> dict[str, Any]:
    out = dict(obj)
    out[key] = fn(out)
    return out


def _mk_ns(
    nid: str,
    kind: str = "plugin",
    state: str = "populated",
    declared_tool_count: int = 1,
    *,
    is_known: bool = True,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ltd.NAMESPACE_SCHEMA,
            "namespace_id": nid,
            "namespace_kind": kind,
            "namespace_state": state,
            "declared_tool_count": declared_tool_count,
            "is_known": is_known,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ltd.compute_namespace_seal,
        "namespace_seal",
    )


def _mk_tool(
    tid: str,
    nid: str,
    schema_digest: str | None,
    return_digest: str | None,
    *,
    plugin_id: str | None = "plugin-a",
    tool_kind: str = "plugin_tool",
    tool_version: str = "1.0.0",
    params: dict[str, str] | None = None,
    effect_level: str = "read",
    disclosure_state: str = "described",
    visibility: str = "accessible",
    error_class: str | None = None,
    error_message: str | None = None,
    completeness_claimed_over_subset: bool = False,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ltd.TOOL_SCHEMA,
            "tool_id": tid,
            "namespace_id": nid,
            "plugin_id": plugin_id,
            "tool_kind": tool_kind,
            "tool_version": tool_version,
            "schema_digest": schema_digest,
            "params": {"query": "str"} if params is None else params,
            "effect_level": effect_level,
            "return_shape_digest": return_digest,
            "disclosure_state": disclosure_state,
            "visibility": visibility,
            "error_class": error_class,
            "error_message": error_message,
            "completeness_claimed_over_subset": completeness_claimed_over_subset,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ltd.compute_tool_seal,
        "tool_seal",
    )


def _mk_describe(
    did: str,
    tid: str,
    nid: str,
    schema_digest: str | None,
    return_digest: str | None,
    *,
    described_tool_version: str = "1.0.0",
    described_params: dict[str, str] | None = None,
    described_effect_level: str = "read",
    described_at: str = T_DESC,
    claimed_current: bool = True,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ltd.DESCRIBE_SCHEMA,
            "describe_id": did,
            "tool_id": tid,
            "namespace_id": nid,
            "described_tool_version": described_tool_version,
            "described_schema_digest": schema_digest,
            "described_params": {"query": "str"} if described_params is None else described_params,
            "described_effect_level": described_effect_level,
            "described_return_shape_digest": return_digest,
            "described_at_utc": described_at,
            "claimed_current": claimed_current,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ltd.compute_describe_seal,
        "describe_seal",
    )


def _mk_doc(
    did: str,
    pid: str,
    nid: str,
    doc_digest: str | None,
    *,
    tool_id: str | None = "tool-1",
    doc_kind: str = "plugin_doc",
    doc_version: str = "1.0.0",
    read_at: str | None = T_DOC_READ,
    claimed_params: dict[str, str] | None = None,
    claimed_effect_level: str | None = "read",
    claimed_current: bool = True,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ltd.DOC_SCHEMA,
            "doc_id": did,
            "plugin_id": pid,
            "namespace_id": nid,
            "tool_id": tool_id,
            "doc_kind": doc_kind,
            "doc_version": doc_version,
            "doc_digest": doc_digest,
            "read_at_utc": read_at,
            "claimed_params": {"query": "str"} if claimed_params is None else claimed_params,
            "claimed_effect_level": claimed_effect_level,
            "claimed_current": claimed_current,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ltd.compute_doc_seal,
        "doc_seal",
    )


def _mk_use(
    uid: str,
    tid: str,
    nid: str,
    *,
    plugin_id: str | None = "plugin-a",
    use_kind: str = "call",
    describe_id: str | None = "dsc-1",
    doc_id: str | None = "doc-1",
    plugin_version_at_use: str | None = "1.0.0",
    used_at: str = T_USE,
    relied_on_describe: bool = True,
    relied_on_doc: bool = True,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ltd.USE_SCHEMA,
            "use_id": uid,
            "tool_id": tid,
            "namespace_id": nid,
            "plugin_id": plugin_id,
            "use_kind": use_kind,
            "describe_id": describe_id,
            "doc_id": doc_id,
            "plugin_version_at_use": plugin_version_at_use,
            "used_at_utc": used_at,
            "relied_on_describe": relied_on_describe,
            "relied_on_doc": relied_on_doc,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ltd.compute_use_seal,
        "use_seal",
    )


def _mk_saving(
    sid: str,
    *,
    tool_id: str | None = None,
    namespace_id: str | None = None,
    saving_scope: str = "bounded_case",
    baseline: int = 1200,
    stub: int = 150,
    desc_oh: int = 200,
    doc_oh: int = 150,
    claimed_gross: int | None = 1050,
    claimed_net: int | None = 700,
    presented_as_net: bool = True,
    presented_as_fleet_saving: bool = False,
    fleet_id: str | None = "fleet-a",
    surface: str = "generic_fixture",
    rec_at: str = T_REC,
    current: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ltd.SAVING_SCHEMA,
            "saving_id": sid,
            "tool_id": tool_id,
            "namespace_id": namespace_id,
            "saving_scope": saving_scope,
            "baseline_full_schema_tokens": baseline,
            "lazy_stub_tokens": stub,
            "describe_overhead_tokens": desc_oh,
            "doc_read_overhead_tokens": doc_oh,
            "claimed_gross_saving_tokens": claimed_gross,
            "claimed_net_saving_tokens": claimed_net,
            "presented_as_net": presented_as_net,
            "presented_as_fleet_saving": presented_as_fleet_saving,
            "fleet_id": fleet_id,
            "surface": surface,
            "recorded_at_utc": rec_at,
            "declared_current": current,
            "declared_label": label,
        },
        ltd.compute_saving_seal,
        "saving_seal",
    )


def _mk_inv(
    namespaces: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    describes: list[dict[str, Any]],
    docs: list[dict[str, Any]],
    uses: list[dict[str, Any]],
    savings: list[dict[str, Any]],
    *,
    plugins: list[str] | None = None,
    scope: str | None = "bounded_case",
    label: str | None = None,
) -> dict[str, Any]:
    return _seal(
        {
            "schema": ltd.INVENTORY_SCHEMA,
            "declared_scope": scope,
            "declared_namespace_ids": [x["namespace_id"] for x in namespaces],
            "declared_namespace_count": len(namespaces),
            "declared_tool_ids": [x["tool_id"] for x in tools],
            "declared_tool_count": len(tools),
            "declared_describe_ids": [x["describe_id"] for x in describes],
            "declared_describe_count": len(describes),
            "declared_doc_ids": [x["doc_id"] for x in docs],
            "declared_doc_count": len(docs),
            "declared_use_ids": [x["use_id"] for x in uses],
            "declared_use_count": len(uses),
            "declared_saving_ids": [x["saving_id"] for x in savings],
            "declared_saving_count": len(savings),
            "declared_plugin_ids": ["plugin-a"] if plugins is None else plugins,
            "declared_label": label,
        },
        ltd.compute_inventory_seal,
        "inventory_seal",
    )


def _re_inv(src: dict[str, Any]) -> None:
    src["inventory"] = _mk_inv(
        src["namespaces"],
        src["tools"],
        src["describes"],
        src["docs"],
        src["uses"],
        src["savings"],
        plugins=src["inventory"]["declared_plugin_ids"],
        scope=src["inventory"]["declared_scope"],
        label=src["inventory"]["declared_label"],
    )


def _base_complete_source() -> dict[str, Any]:
    namespaces = [
        _mk_ns("ns-plugin-a", kind="plugin", state="populated", declared_tool_count=1),
        _mk_ns("ns-builtin", kind="builtin", state="populated", declared_tool_count=1),
        _mk_ns("ns-empty", kind="workspace", state="declared_empty", declared_tool_count=0),
    ]
    tools = [
        _mk_tool("tool-1", "ns-plugin-a", DIG_SCHEMA_1, DIG_RET_1, plugin_id="plugin-a", tool_kind="plugin_tool"),
        _mk_tool("tool-2", "ns-builtin", DIG_SCHEMA_2, DIG_RET_2, plugin_id=None, tool_kind="read_tool"),
    ]
    describes = [
        _mk_describe("dsc-1", "tool-1", "ns-plugin-a", DIG_SCHEMA_1, DIG_RET_1),
        _mk_describe("dsc-2", "tool-2", "ns-builtin", DIG_SCHEMA_2, DIG_RET_2),
    ]
    docs = [
        _mk_doc("doc-1", "plugin-a", "ns-plugin-a", DIG_DOC_1, tool_id="tool-1"),
    ]
    uses = [
        _mk_use("use-1", "tool-1", "ns-plugin-a", plugin_id="plugin-a", describe_id="dsc-1", doc_id="doc-1"),
        _mk_use("use-2", "tool-2", "ns-builtin", plugin_id=None, describe_id="dsc-2", doc_id=None, relied_on_doc=False),
    ]
    savings = [
        _mk_saving("sav-1", saving_scope="bounded_case", baseline=1200, stub=150, desc_oh=200, doc_oh=150, claimed_gross=1050, claimed_net=700),
    ]
    return {
        "disclosure_run_id": "run-complete-1",
        "surface": "generic_fixture",
        "fleet_id": "fleet-a",
        "node_id": "ltd-hub-a",
        "as_of_utc": AS_OF,
        "inventory": _mk_inv(namespaces, tools, describes, docs, uses, savings),
        "namespaces": namespaces,
        "tools": tools,
        "describes": describes,
        "docs": docs,
        "uses": uses,
        "savings": savings,
        "policy": None,
        "declared_label": "verified",
        "declared_scope": "bounded_case",
    }


def test_honest_complete_control_and_determinism() -> None:
    src = _base_complete_source()
    rep = ltd.evaluate_lazy_tool_disclosure(**src)
    assert rep["verdict"] == ltd.VERDICT_COMPLETE
    assert rep["absence_claimable"] is False
    assert rep["compression_fidelity_surface"] == "tool_schema_not_prose"
    assert rep["disclosure_denominator"] == {
        "tools_total": 2,
        "described": 2,
        "undisclosed_declared": 0,
        "hidden_or_missing": 0,
        "unknown": 0,
        "reconciled": True,
    }
    assert rep["namespace_denominator"] == {
        "namespaces_total": 3,
        "populated": 2,
        "declared_empty": 1,
        "unknown": 0,
        "reconciled": True,
    }
    assert rep["describe_denominator"] == {
        "describes_total": 2,
        "fresh_exact": 2,
        "drifted": 0,
        "stale": 0,
        "unknown": 0,
        "reconciled": True,
    }
    assert rep["doc_denominator"] == {
        "docs_total": 1,
        "current_read_before_use": 1,
        "unread": 0,
        "stale": 0,
        "drifted": 0,
        "unknown": 0,
        "reconciled": True,
    }
    assert rep["saving_denominator"]["total_net_saving_tokens"] == 700
    assert rep["saving_denominator"]["reconciled"] is True

    # Shuffled input produces identical verdict & seal
    shuf = copy.deepcopy(src)
    shuf["namespaces"].reverse()
    shuf["tools"].reverse()
    shuf["describes"].reverse()
    shuf["uses"].reverse()
    rep_s = ltd.evaluate_lazy_tool_disclosure(**shuf)
    assert rep_s["verdict"] == rep["verdict"]
    assert rep_s["report_seal"] == rep["report_seal"]

    # Export & projection surfaces succeed with source rederivation
    kg = ltd.export_ltd_kg_triples(rep, source=src)
    assert kg["verdict"] == ltd.VERDICT_COMPLETE
    assert kg["absence_claimable"] is False
    assert kg["verification_mode"] == "source_rederived"
    assert ltd.project_to_portal_hub(rep, source=src)["verdict"] == ltd.VERDICT_COMPLETE
    assert ltd.project_to_model_gateway(rep, source=src)["allow_lazy_disclosure_pass"] is True
    assert ltd.project_to_policy_compile(rep, source=src)["policy_gate_pass"] is True


def test_disclosure_denominator_undisclosed_and_subset_claims() -> None:
    # Undisclosed tool (not acted on, non-favourable label) -> partial
    src_p = _base_complete_source()
    src_p["declared_label"] = None
    t2 = dict(src_p["tools"][1])
    t2["disclosure_state"] = "undisclosed_declared"
    src_p["tools"][1] = _seal(t2, ltd.compute_tool_seal, "tool_seal")
    src_p["uses"] = [src_p["uses"][0]]
    _re_inv(src_p)
    rep_p = ltd.evaluate_lazy_tool_disclosure(**src_p)
    assert rep_p["verdict"] == ltd.VERDICT_PARTIAL
    assert rep_p["disclosure_denominator"]["undisclosed_declared"] == 1

    # Acting on an undisclosed tool -> blocked
    src_act = _base_complete_source()
    t2 = dict(src_act["tools"][1])
    t2["disclosure_state"] = "undisclosed_declared"
    src_act["tools"][1] = _seal(t2, ltd.compute_tool_seal, "tool_seal")
    rep_act = ltd.evaluate_lazy_tool_disclosure(**src_act)
    assert rep_act["verdict"] == ltd.VERDICT_BLOCKED
    assert any("acted_on_undisclosed_tool" in v for v in rep_act["disclosure_violations"])

    # Completeness claimed over described subset -> blocked
    src_sub = _base_complete_source()
    t2 = dict(src_sub["tools"][1])
    t2["disclosure_state"] = "undisclosed_declared"
    src_sub["tools"][1] = _seal(t2, ltd.compute_tool_seal, "tool_seal")
    t1 = dict(src_sub["tools"][0])
    t1["completeness_claimed_over_subset"] = True
    src_sub["tools"][0] = _seal(t1, ltd.compute_tool_seal, "tool_seal")
    src_sub["uses"] = [src_sub["uses"][0]]
    _re_inv(src_sub)
    assert ltd.evaluate_lazy_tool_disclosure(**src_sub)["verdict"] == ltd.VERDICT_BLOCKED

    # Tool claimed described without describe record -> blocked
    src_nd = _base_complete_source()
    src_nd["describes"] = [src_nd["describes"][0]]
    src_nd["uses"] = [src_nd["uses"][0]]
    _re_inv(src_nd)
    rep_nd = ltd.evaluate_lazy_tool_disclosure(**src_nd)
    assert rep_nd["verdict"] == ltd.VERDICT_BLOCKED
    assert any("tool_claimed_described_without_describe_record" in c for c in rep_nd["contradictions"])


@pytest.mark.parametrize("scope_lbl", ["bounded_case", "whole_fleet", "alltools", "entirenamespaces", None])
def test_zero_tool_denominator_unknown_under_every_scope(scope_lbl: str | None) -> None:
    nss = [_mk_ns("ns-empty", kind="workspace", state="declared_empty", declared_tool_count=0)]
    savs = [_mk_saving("sav-1", saving_scope="bounded_case")]
    inv = _mk_inv(nss, [], [], [], [], savs, plugins=[], scope=scope_lbl)
    rep = ltd.evaluate_lazy_tool_disclosure(
        disclosure_run_id="zero-tools",
        as_of_utc=AS_OF,
        inventory=inv,
        namespaces=nss,
        tools=[],
        describes=[],
        docs=[],
        uses=[],
        savings=savs,
        declared_scope=scope_lbl,
    )
    assert rep["verdict"] == ltd.VERDICT_UNKNOWN
    assert "zero_tool_denominator" in rep["reasons"]


def test_describe_fidelity_drift_and_ghost_reference() -> None:
    for mut in ("digest", "param_removed", "param_retyped", "effect_widened", "return_shape"):
        src = _base_complete_source()
        d = dict(src["describes"][0])
        if mut == "digest":
            d["described_schema_digest"] = ltd.compute_digest("drifted-schema")
        elif mut == "param_removed":
            d["described_params"] = {}
        elif mut == "param_retyped":
            d["described_params"] = {"query": "int"}
        elif mut == "effect_widened":
            d["described_effect_level"] = "destructive"
        elif mut == "return_shape":
            d["described_return_shape_digest"] = ltd.compute_digest("drifted-return")
        src["describes"][0] = _seal(d, ltd.compute_describe_seal, "describe_seal")
        rep = ltd.evaluate_lazy_tool_disclosure(**src)
        assert rep["verdict"] == ltd.VERDICT_BLOCKED, mut
        assert rep["describe_denominator"]["drifted"] == 1, mut
        assert any("call_by_stale_or_drifted_description" in v for v in rep["describe_violations"]), mut

    # Describe for different version -> ghost/contradiction, never complete
    src_v = _base_complete_source()
    d = dict(src_v["describes"][0])
    d["described_tool_version"] = "0.9.0"
    src_v["describes"][0] = _seal(d, ltd.compute_describe_seal, "describe_seal")
    rep_v = ltd.evaluate_lazy_tool_disclosure(**src_v)
    assert rep_v["verdict"] == ltd.VERDICT_BLOCKED
    assert any("describe_version_mismatch" in g for g in rep_v["ghost_records"])

    # Describe for different tool (ghost reference)
    src_gt = _base_complete_source()
    d = dict(src_gt["describes"][0])
    d["tool_id"] = "tool-ghost"
    src_gt["describes"][0] = _seal(d, ltd.compute_describe_seal, "describe_seal")
    rep_gt = ltd.evaluate_lazy_tool_disclosure(**src_gt)
    assert rep_gt["verdict"] != ltd.VERDICT_COMPLETE
    assert any("ghost_describe_tool" in g for g in rep_gt["ghost_records"])

    # Describe for different namespace -> binding violation blocked
    src_gn = _base_complete_source()
    d = dict(src_gn["describes"][0])
    d["namespace_id"] = "ns-builtin"
    src_gn["describes"][0] = _seal(d, ltd.compute_describe_seal, "describe_seal")
    assert ltd.evaluate_lazy_tool_disclosure(**src_gn)["verdict"] == ltd.VERDICT_BLOCKED


def test_doc_before_use_evidence_and_schema_governs() -> None:
    # Unread doc -> blocked when used
    src_u = _base_complete_source()
    doc = dict(src_u["docs"][0])
    doc["read_at_utc"] = None
    src_u["docs"][0] = _seal(doc, ltd.compute_doc_seal, "doc_seal")
    rep_u = ltd.evaluate_lazy_tool_disclosure(**src_u)
    assert rep_u["verdict"] == ltd.VERDICT_BLOCKED
    assert rep_u["doc_denominator"]["unread"] == 1

    # Read after use (temporal order from timestamps, not list position!) -> blocked
    src_a = _base_complete_source()
    doc = dict(src_a["docs"][0])
    doc["read_at_utc"] = "2026-12-30T10:45:00Z"  # after T_USE (10:30:00Z)
    src_a["docs"][0] = _seal(doc, ltd.compute_doc_seal, "doc_seal")
    rep_a = ltd.evaluate_lazy_tool_disclosure(**src_a)
    assert rep_a["verdict"] == ltd.VERDICT_BLOCKED
    assert any("doc_read_after_use" in v for v in rep_a["doc_violations"])

    # Equal boundary read_at == used_at -> unknown
    src_eq = _base_complete_source()
    doc = dict(src_eq["docs"][0])
    doc["read_at_utc"] = T_USE
    src_eq["docs"][0] = _seal(doc, ltd.compute_doc_seal, "doc_seal")
    assert ltd.evaluate_lazy_tool_disclosure(**src_eq)["verdict"] != ltd.VERDICT_COMPLETE

    # Stale doc version vs plugin version at use -> blocked
    src_st = _base_complete_source()
    doc = dict(src_st["docs"][0])
    doc["doc_version"] = "0.5.0"
    src_st["docs"][0] = _seal(doc, ltd.compute_doc_seal, "doc_seal")
    assert ltd.evaluate_lazy_tool_disclosure(**src_st)["verdict"] == ltd.VERDICT_BLOCKED

    # Doc for a different plugin -> blocked
    src_dp = _base_complete_source()
    doc = dict(src_dp["docs"][0])
    doc["plugin_id"] = "plugin-other"
    src_dp["docs"][0] = _seal(doc, ltd.compute_doc_seal, "doc_seal")
    rep_dp = ltd.evaluate_lazy_tool_disclosure(**src_dp)
    assert rep_dp["verdict"] == ltd.VERDICT_BLOCKED
    assert any("doc_for_different_plugin" in b for b in rep_dp["binding_violations"])

    # Missing doc for plugin use -> partial (with no favourable label)
    src_md = _base_complete_source()
    src_md["declared_label"] = None
    src_md["docs"] = []
    u0 = dict(src_md["uses"][0])
    u0["doc_id"] = None
    u0["relied_on_doc"] = True
    src_md["uses"][0] = _seal(u0, ltd.compute_use_seal, "use_seal")
    _re_inv(src_md)
    assert ltd.evaluate_lazy_tool_disclosure(**src_md)["verdict"] == ltd.VERDICT_PARTIAL

    # Docs never authority over shape: doc claiming absent param / wrong effect -> drift blocked
    for mode in ("absent_param", "wrong_effect"):
        src_dr = _base_complete_source()
        doc = dict(src_dr["docs"][0])
        if mode == "absent_param":
            doc["claimed_params"] = {"query": "str", "ghost_param": "str"}
        else:
            doc["claimed_effect_level"] = "admin"
        src_dr["docs"][0] = _seal(doc, ltd.compute_doc_seal, "doc_seal")
        rep_dr = ltd.evaluate_lazy_tool_disclosure(**src_dr)
        assert rep_dr["verdict"] == ltd.VERDICT_BLOCKED, mode
        assert rep_dr["doc_denominator"]["drifted"] == 1, mode


def test_net_saving_honesty_and_subset_fleet_claim() -> None:
    # Gross saving presented as net -> blocked
    src_g = _base_complete_source()
    sv = dict(src_g["savings"][0])
    sv["claimed_net_saving_tokens"] = 1050  # equals gross, ignores 350 overhead!
    sv["presented_as_net"] = True
    src_g["savings"][0] = _seal(sv, ltd.compute_saving_seal, "saving_seal")
    rep_g = ltd.evaluate_lazy_tool_disclosure(**src_g)
    assert rep_g["verdict"] == ltd.VERDICT_BLOCKED
    assert any("gross_saving_presented_as_net" in v for v in rep_g["saving_violations"])

    # Negative net saving honestly named -> partial (never rounded to saving!)
    src_neg = _base_complete_source()
    src_neg["declared_label"] = None
    sv = dict(src_neg["savings"][0])
    sv["baseline_full_schema_tokens"] = 200
    sv["lazy_stub_tokens"] = 100
    sv["describe_overhead_tokens"] = 150
    sv["doc_read_overhead_tokens"] = 100
    sv["claimed_gross_saving_tokens"] = 100
    sv["claimed_net_saving_tokens"] = -150
    sv["presented_as_net"] = False
    src_neg["savings"][0] = _seal(sv, ltd.compute_saving_seal, "saving_seal")
    rep_neg = ltd.evaluate_lazy_tool_disclosure(**src_neg)
    assert rep_neg["verdict"] == ltd.VERDICT_PARTIAL
    assert rep_neg["saving_denominator"]["negative_net"] == 1
    assert rep_neg["saving_denominator"]["total_net_saving_tokens"] == -150
    assert any("negative_net_saving" in x for x in rep_neg["negative_or_zero_net_savings"])
    # Exporting a negative-net-saving report must succeed with exact signed total
    kg_neg = ltd.export_ltd_kg_triples(rep_neg, source=src_neg)
    assert kg_neg["verdict"] == ltd.VERDICT_PARTIAL
    assert ltd.project_to_model_gateway(rep_neg, source=src_neg)["total_net_saving_tokens"] == -150

    # Zero net saving with favourable label -> blocked
    src_z = _base_complete_source()
    sv = dict(src_z["savings"][0])
    sv["baseline_full_schema_tokens"] = 500
    sv["lazy_stub_tokens"] = 100
    sv["describe_overhead_tokens"] = 200
    sv["doc_read_overhead_tokens"] = 200
    sv["claimed_gross_saving_tokens"] = 400
    sv["claimed_net_saving_tokens"] = 0
    src_z["savings"][0] = _seal(sv, ltd.compute_saving_seal, "saving_seal")
    assert ltd.evaluate_lazy_tool_disclosure(**src_z)["verdict"] == ltd.VERDICT_BLOCKED

    # Subset saving presented as fleet saving -> blocked
    src_sf = _base_complete_source()
    sv = dict(src_sf["savings"][0])
    sv["tool_id"] = "tool-1"
    sv["presented_as_fleet_saving"] = True
    src_sf["savings"][0] = _seal(sv, ltd.compute_saving_seal, "saving_seal")
    rep_sf = ltd.evaluate_lazy_tool_disclosure(**src_sf)
    assert rep_sf["verdict"] == ltd.VERDICT_BLOCKED
    assert any("subset_saving_presented_as_fleet" in v for v in rep_sf["saving_violations"])


def test_namespace_discovery_and_existence_hiding() -> None:
    # Unknown/garbage namespace -> unknown, never empty-complete
    src_unk = _base_complete_source()
    src_unk["namespaces"].append(_mk_ns("ns-mystery", kind="alien_ns", state="unknown", declared_tool_count=0, is_known=False))
    _re_inv(src_unk)
    rep_unk = ltd.evaluate_lazy_tool_disclosure(**src_unk)
    assert rep_unk["verdict"] == ltd.VERDICT_UNKNOWN
    assert rep_unk["namespace_denominator"]["unknown"] == 1
    assert rep_unk["namespace_denominator"]["declared_empty"] == 1

    # Declared-empty namespace that actually contains a tool -> blocked
    src_em = _base_complete_source()
    ns0 = dict(src_em["namespaces"][0])
    ns0["namespace_state"] = "declared_empty"
    ns0["declared_tool_count"] = 0
    src_em["namespaces"][0] = _seal(ns0, ltd.compute_namespace_seal, "namespace_seal")
    assert ltd.evaluate_lazy_tool_disclosure(**src_em)["verdict"] == ltd.VERDICT_BLOCKED

    # Forbidden / private / missing tools share identical existence-hiding shape & pooled count
    outcomes = set()
    for vis in ("forbidden", "private", "missing"):
        src_h = _base_complete_source()
        t = dict(src_h["tools"][1])
        t["visibility"] = vis
        t["error_class"] = ltd.HIDDEN_ERROR_CLASS
        t["error_message"] = ltd.HIDDEN_ERROR_MESSAGE
        src_h["tools"][1] = _seal(t, ltd.compute_tool_seal, "tool_seal")
        rep_h = ltd.evaluate_lazy_tool_disclosure(**src_h)
        rec = [r for r in rep_h["tool_records"] if r["tool_id"] == "tool-2"][0]
        outcomes.add((rec["response_outcome"], rec["error_class"], rec["error_message"]))
        assert rep_h["hidden_or_missing_tools_count"] == 1
    assert outcomes == {(ltd.HIDDEN_OUTCOME, ltd.HIDDEN_ERROR_CLASS, ltd.HIDDEN_ERROR_MESSAGE)}

    # Non-uniform error message leaks existence -> blocked
    src_lk = _base_complete_source()
    t = dict(src_lk["tools"][1])
    t["visibility"] = "forbidden"
    t["error_message"] = "tool exists in admin namespace but forbidden"
    src_lk["tools"][1] = _seal(t, ltd.compute_tool_seal, "tool_seal")
    assert ltd.evaluate_lazy_tool_disclosure(**src_lk)["verdict"] == ltd.VERDICT_BLOCKED


def test_inventory_completeness_weakening_and_scope_closed_set() -> None:
    # Missing inventory -> unknown
    src_no = _base_complete_source()
    src_no["inventory"] = None
    assert ltd.evaluate_lazy_tool_disclosure(**src_no)["verdict"] == ltd.VERDICT_UNKNOWN

    # Unknown declared_scope -> never complete
    for bad_scope in ("banana", "alltools", "WHOLE-CATALOG", "custom_scope_xyz"):
        src_sc = _base_complete_source()
        src_sc["declared_scope"] = bad_scope
        src_sc["inventory"] = _mk_inv(
            src_sc["namespaces"],
            src_sc["tools"],
            src_sc["describes"],
            src_sc["docs"],
            src_sc["uses"],
            src_sc["savings"],
            scope=bad_scope,
        )
        rep_sc = ltd.evaluate_lazy_tool_disclosure(**src_sc)
        assert rep_sc["verdict"] != ltd.VERDICT_COMPLETE, bad_scope
        assert any("unknown_declared_scope" in u for u in rep_sc["unknown_kinds"]), bad_scope

    # Inventory weakening against reference_inventory -> blocked
    src_wk = _base_complete_source()
    src_wk["reference_inventory"] = {
        "tool_ids": ["tool-1", "tool-2", "tool-undisclosed-dropped"],
        "doc_ids": ["doc-1", "doc-unread-dropped"],
    }
    rep_wk = ltd.evaluate_lazy_tool_disclosure(**src_wk)
    assert rep_wk["verdict"] == ltd.VERDICT_BLOCKED
    assert len(rep_wk["inventory_weakening"]) >= 2

    # Subset presented as all namespaces (concatenated synonym) -> blocked
    src_ss = _base_complete_source()
    src_ss["declared_scope"] = "allnamespaces"
    src_ss["reference_inventory"] = {"namespace_ids": ["ns-plugin-a", "ns-builtin", "ns-empty", "ns-extra"]}
    rep_ss = ltd.evaluate_lazy_tool_disclosure(**src_ss)
    assert rep_ss["verdict"] == ltd.VERDICT_BLOCKED
    assert any("subset_presented_as_whole_scope" in r for r in rep_ss["reasons"])

    # Duplicate tool records deduped and flagged -> never complete
    src_dup = _base_complete_source()
    src_dup["tools"].append(copy.deepcopy(src_dup["tools"][0]))
    _re_inv(src_dup)
    assert ltd.evaluate_lazy_tool_disclosure(**src_dup)["verdict"] != ltd.VERDICT_COMPLETE


def test_metamorphic_surface_form_and_held_out_polarity_probes() -> None:
    src = _base_complete_source()
    assert ltd.evaluate_lazy_tool_disclosure(**src)["verdict"] == ltd.VERDICT_COMPLETE

    # Digest format variant (bare uppercase 64-hex) preserves verdict
    src_dig = copy.deepcopy(src)
    bare_upper = DIG_SCHEMA_1.split(":", 1)[1].upper()
    t0 = dict(src_dig["tools"][0])
    t0["schema_digest"] = bare_upper
    src_dig["tools"][0] = _seal(t0, ltd.compute_tool_seal, "tool_seal")
    d0 = dict(src_dig["describes"][0])
    d0["described_schema_digest"] = bare_upper
    src_dig["describes"][0] = _seal(d0, ltd.compute_describe_seal, "describe_seal")
    assert ltd.evaluate_lazy_tool_disclosure(**src_dig)["verdict"] == ltd.VERDICT_COMPLETE

    # Tool-id case/separator variant preserves verdict
    src_sp = copy.deepcopy(src)
    src_sp["declared_scope"] = "Bounded-Case"
    src_sp["inventory"] = _mk_inv(
        src_sp["namespaces"],
        src_sp["tools"],
        src_sp["describes"],
        src_sp["docs"],
        src_sp["uses"],
        src_sp["savings"],
        scope="bounded_case",
    )
    assert ltd.evaluate_lazy_tool_disclosure(**src_sp)["verdict"] == ltd.VERDICT_COMPLETE

    # Held-out hedging/minimizing/negating polarity modifiers -> unknown_polarity
    for lbl in ("mostly-described", "effectively-current", "near-complete-disclosure", "almost-verified", "nominally-fresh"):
        src_p = _base_complete_source()
        src_p["declared_label"] = lbl
        assert ltd.evaluate_lazy_tool_disclosure(**src_p)["verdict"] == ltd.VERDICT_UNKNOWN_POLARITY, lbl

    # Encoded declared_label (base64) refused / never passes clean
    enc = base64.b64encode(b"verified").decode("ascii")
    src_enc = _base_complete_source()
    ns = dict(src_enc["namespaces"][0])
    ns["declared_label"] = enc
    src_enc["namespaces"][0] = _seal(ns, ltd.compute_namespace_seal, "namespace_seal")
    assert ltd.evaluate_lazy_tool_disclosure(**src_enc)["verdict"] != ltd.VERDICT_COMPLETE


def test_negative_matrix_types_policy_secrets_forgery_and_bounds() -> None:
    src = _base_complete_source()

    # Policy floors & strict types
    with pytest.raises(ltd.LazyToolDisclosureFailure):
        ltd.validate_policy({"require_describe_fidelity": False})
    with pytest.raises(ltd.LazyToolDisclosureFailure):
        ltd.validate_policy({"require_doc_before_use": False})
    with pytest.raises(ltd.LazyToolDisclosureFailure):
        ltd.validate_policy({"max_tools": "false"})
    with pytest.raises(ltd.LazyToolDisclosureFailure):
        ltd.validate_policy({"max_tools": True})
    with pytest.raises(ltd.LazyToolDisclosureFailure):
        ltd.validate_policy({"max_tools": float("nan")})
    with pytest.raises(ltd.LazyToolDisclosureFailure):
        ltd.validate_policy({"max_tools": 10**400})
    with pytest.raises(ltd.LazyToolDisclosureFailure):
        ltd.validate_policy({"unknown_key": 1})

    # Boundary-at-floor policy accepted
    floor_pol = {
        **ltd.DEFAULT_POLICY,
        "max_namespaces": 3,
        "max_tools": 2,
        "max_describes": 2,
        "max_docs": 1,
        "max_uses": 2,
        "max_savings": 1,
        "max_tokens_per_record": 1200,
    }
    assert ltd.evaluate_lazy_tool_disclosure(**{**src, "policy": floor_pol})["verdict"] == ltd.VERDICT_COMPLETE

    # Secret-shaped and home-path labels demote verdict (redaction alone never passes!)
    for bad_val in ("ghp_" + "M" * 36, "/home/exampleuser/secrets", "C:\\Users\\exampleuser\\docs", "dev@example.org"):
        src_s = _base_complete_source()
        t0 = dict(src_s["tools"][0])
        t0["error_message"] = bad_val
        src_s["tools"][0] = _seal(t0, ltd.compute_tool_seal, "tool_seal")
        rep_s = ltd.evaluate_lazy_tool_disclosure(**src_s)
        assert rep_s["verdict"] == ltd.VERDICT_BLOCKED
        assert bad_val not in str(rep_s)
        assert rep_s["counts"]["secret_redactions_count"] >= 1

    # Missing/forged seal -> typed failure on every surface, never raw KeyError
    rep_ok = ltd.evaluate_lazy_tool_disclosure(**src)
    no_seal = copy.deepcopy(rep_ok)
    no_seal.pop("report_seal", None)
    with pytest.raises(ltd.LazyToolDisclosureFailure, match="missing_seal"):
        ltd.export_ltd_kg_triples(no_seal)

    # Resealed verdict flip rejected on every export/projection surface via shared guard
    src_blk = _base_complete_source()
    sv = dict(src_blk["savings"][0])
    sv["claimed_net_saving_tokens"] = 1050
    src_blk["savings"][0] = _seal(sv, ltd.compute_saving_seal, "saving_seal")
    rep_blk = ltd.evaluate_lazy_tool_disclosure(**src_blk)
    assert rep_blk["verdict"] == ltd.VERDICT_BLOCKED
    forged = copy.deepcopy(rep_blk)
    forged["verdict"] = ltd.VERDICT_COMPLETE
    forged["disclosure_phase"] = "reconciled"
    forged["report_seal"] = ltd.compute_report_seal(forged)
    for fn in (
        ltd.export_ltd_kg_triples,
        ltd.project_to_portal_hub,
        ltd.project_to_model_gateway,
        ltd.project_to_policy_compile,
    ):
        with pytest.raises(ltd.LazyToolDisclosureFailure):
            fn(forged)

    # Resealed report with unknown declared_scope rejected
    forged_sc = copy.deepcopy(rep_ok)
    forged_sc["declared_scope"] = "banana"
    forged_sc["report_seal"] = ltd.compute_report_seal(forged_sc)
    with pytest.raises(ltd.LazyToolDisclosureFailure):
        ltd.export_ltd_kg_triples(forged_sc)

    # Cross-fleet & cross-surface replay blocked
    assert ltd.evaluate_lazy_tool_disclosure(**{**src, "fleet_id": "fleet-other"})["verdict"] == ltd.VERDICT_BLOCKED
    assert ltd.evaluate_lazy_tool_disclosure(**{**src, "surface": "portal_hub"})["verdict"] == ltd.VERDICT_BLOCKED

    # Benign resealed-identical export reports seal-only mode label
    ident = copy.deepcopy(rep_ok)
    ident["report_seal"] = ltd.compute_report_seal(ident)
    assert ltd.export_ltd_kg_triples(ident)["verification_mode"] == "seal_and_shape_only_not_source_rederived"
    assert ltd.project_to_policy_compile(ident, source=src)["policy_gate_pass"] is True


def test_extra_metamorphic_flips_unknown_kinds_null_inputs_and_record_binding() -> None:
    # Missing/null at every level never fabricates pass
    with pytest.raises(ltd.LazyToolDisclosureFailure):
        ltd.evaluate_lazy_tool_disclosure(disclosure_run_id="null-as-of", as_of_utc=None)
    rep_empty = ltd.evaluate_lazy_tool_disclosure(
        disclosure_run_id="all-null",
        as_of_utc=AS_OF,
        inventory=None,
        namespaces=None,
        tools=None,
        describes=None,
        docs=None,
        uses=None,
        savings=None,
    )
    assert rep_empty["verdict"] == ltd.VERDICT_UNKNOWN
    assert rep_empty["absence_claimable"] is False

    # Unknown tool_kind and doc_kind become unknown cells (never dropped)
    src_tk = _base_complete_source()
    t0 = dict(src_tk["tools"][0])
    t0["tool_kind"] = "teleport_tool"
    src_tk["tools"][0] = _seal(t0, ltd.compute_tool_seal, "tool_seal")
    rep_tk = ltd.evaluate_lazy_tool_disclosure(**src_tk)
    assert rep_tk["verdict"] == ltd.VERDICT_UNKNOWN
    assert rep_tk["disclosure_denominator"]["unknown"] == 1
    assert any("unknown_tool_kind" in u for u in rep_tk["unknown_kinds"])

    src_dk = _base_complete_source()
    dc0 = dict(src_dk["docs"][0])
    dc0["doc_kind"] = "mystery_doc"
    src_dk["docs"][0] = _seal(dc0, ltd.compute_doc_seal, "doc_seal")
    rep_dk = ltd.evaluate_lazy_tool_disclosure(**src_dk)
    assert rep_dk["verdict"] == ltd.VERDICT_UNKNOWN
    assert rep_dk["doc_denominator"]["unknown"] == 1
    assert any("unknown_doc_kind" in u for u in rep_dk["unknown_kinds"])

    # Meaning-inverting flips: never clean
    for flip in ("disc_undisc", "fresh_stale", "read_before_after", "net_saving_cost", "empty_unknown_ns"):
        src_f = _base_complete_source()
        if flip == "disc_undisc":
            t = dict(src_f["tools"][0])
            t["disclosure_state"] = "undisclosed_declared"
            src_f["tools"][0] = _seal(t, ltd.compute_tool_seal, "tool_seal")
        elif flip == "fresh_stale":
            d = dict(src_f["describes"][0])
            d["declared_current"] = False
            src_f["describes"][0] = _seal(d, ltd.compute_describe_seal, "describe_seal")
        elif flip == "read_before_after":
            dc = dict(src_f["docs"][0])
            dc["read_at_utc"] = "2026-12-30T11:00:00Z"
            src_f["docs"][0] = _seal(dc, ltd.compute_doc_seal, "doc_seal")
            # Shuffle order to verify timestamp governs, never list position
            src_f["uses"].reverse()
        elif flip == "net_saving_cost":
            sv = dict(src_f["savings"][0])
            sv["describe_overhead_tokens"] = 1200
            sv["claimed_net_saving_tokens"] = -300
            src_f["savings"][0] = _seal(sv, ltd.compute_saving_seal, "saving_seal")
        elif flip == "empty_unknown_ns":
            ns = dict(src_f["namespaces"][2])
            ns["namespace_state"] = "unknown"
            src_f["namespaces"][2] = _seal(ns, ltd.compute_namespace_seal, "namespace_seal")
        assert ltd.evaluate_lazy_tool_disclosure(**src_f)["verdict"] != ltd.VERDICT_COMPLETE, flip

    # Record-level declared_label bound across every section
    enc = base64.b64encode(b"verified").decode("ascii")
    for section, fn, skey in (
        ("tools", ltd.compute_tool_seal, "tool_seal"),
        ("describes", ltd.compute_describe_seal, "describe_seal"),
        ("docs", ltd.compute_doc_seal, "doc_seal"),
        ("uses", ltd.compute_use_seal, "use_seal"),
        ("savings", ltd.compute_saving_seal, "saving_seal"),
    ):
        src_rb = _base_complete_source()
        rec = dict(src_rb[section][0])
        rec["declared_label"] = enc
        src_rb[section][0] = _seal(rec, fn, skey)
        assert ltd.evaluate_lazy_tool_disclosure(**src_rb)["verdict"] != ltd.VERDICT_COMPLETE, section

    # Conflicting multiple describe digests for same tool -> blocked
    src_cd = _base_complete_source()
    src_cd["describes"].append(
        _mk_describe("dsc-1b", "tool-1", "ns-plugin-a", ltd.compute_digest("other-schema"), DIG_RET_1)
    )
    _re_inv(src_cd)
    rep_cd = ltd.evaluate_lazy_tool_disclosure(**src_cd)
    assert rep_cd["verdict"] == ltd.VERDICT_BLOCKED
    assert any("conflicting_describes_for_tool" in c for c in rep_cd["contradictions"])

    # Evidence-by-label (none/skip/TODO) never passes clean
    for lbl in ("TODO", "skip", "none", "declared-done"):
        src_ev = _base_complete_source()
        src_ev["declared_label"] = lbl
        assert ltd.evaluate_lazy_tool_disclosure(**src_ev)["verdict"] != ltd.VERDICT_COMPLETE, lbl


# ---------------------------------------------------------------------------
# Item 0 (trend3 #1) — forbidden/private/missing tool visibility enforcement
# ---------------------------------------------------------------------------


def test_item0_non_disclosable_visibility_describe_and_use_blocked_existence_hiding() -> None:
    shapes: dict[str, tuple[str | None, str | None, str | None, int]] = {}
    reasons_by_vis: dict[str, tuple[str, ...]] = {}
    for vis in ("forbidden", "private", "missing"):
        # Described + used -> blocked, uniform existence-hiding shape
        src_du = _base_complete_source()
        t = dict(src_du["tools"][1])
        t["visibility"] = vis
        t["error_class"] = ltd.HIDDEN_ERROR_CLASS
        t["error_message"] = ltd.HIDDEN_ERROR_MESSAGE
        src_du["tools"][1] = _seal(t, ltd.compute_tool_seal, "tool_seal")
        rep_du = ltd.evaluate_lazy_tool_disclosure(**src_du)
        assert rep_du["verdict"] == ltd.VERDICT_BLOCKED, vis
        rec_du = [r for r in rep_du["tool_records"] if r["tool_id"] == "tool-2"][0]
        shapes[vis] = (
            rec_du["response_outcome"],
            rec_du["error_class"],
            rec_du["error_message"],
            rep_du["hidden_or_missing_tools_count"],
        )
        reasons_by_vis[vis] = tuple(rep_du["reasons"])
        assert not any(w in r for r in rep_du["reasons"] for w in ("forbidden", "private")), rep_du["reasons"]

        # Describe-only (no use) -> blocked
        src_d = _base_complete_source()
        t_d = dict(src_d["tools"][1])
        t_d["visibility"] = vis
        t_d["error_class"] = ltd.HIDDEN_ERROR_CLASS
        t_d["error_message"] = ltd.HIDDEN_ERROR_MESSAGE
        src_d["tools"][1] = _seal(t_d, ltd.compute_tool_seal, "tool_seal")
        src_d["uses"] = [u for u in src_d["uses"] if u["tool_id"] != "tool-2"]
        _re_inv(src_d)
        rep_d = ltd.evaluate_lazy_tool_disclosure(**src_d)
        assert rep_d["verdict"] == ltd.VERDICT_BLOCKED, vis

        # Neither described nor used -> complete_verified with existence-hiding cell
        src_n = _base_complete_source()
        t_n = dict(src_n["tools"][1])
        t_n["visibility"] = vis
        t_n["disclosure_state"] = "undisclosed_declared"
        t_n["error_class"] = ltd.HIDDEN_ERROR_CLASS
        t_n["error_message"] = ltd.HIDDEN_ERROR_MESSAGE
        src_n["tools"][1] = _seal(t_n, ltd.compute_tool_seal, "tool_seal")
        src_n["describes"] = [d for d in src_n["describes"] if d["tool_id"] != "tool-2"]
        src_n["uses"] = [u for u in src_n["uses"] if u["tool_id"] != "tool-2"]
        src_n["docs"] = [dc for dc in src_n["docs"] if dc.get("tool_id") != "tool-2"]
        _re_inv(src_n)
        rep_n = ltd.evaluate_lazy_tool_disclosure(**src_n)
        assert rep_n["verdict"] == ltd.VERDICT_COMPLETE, (vis, rep_n["reasons"])
        assert rep_n["disclosure_denominator"]["hidden_or_missing"] == 1
        assert rep_n["disclosure_denominator"]["reconciled"] is True

    # External error/count shape AND reason set strictly identical across forbidden, private, and missing
    assert len(set(shapes.values())) == 1
    assert len(set(reasons_by_vis.values())) == 1


def test_item0_visibility_variants_and_omitted_never_disclosable_by_default() -> None:
    for var in ("FORBIDDEN", "No-Access", "noaccess", "INTERNAL_ONLY", "rolehidden", "NotFound", "not found"):
        src = _base_complete_source()
        t = dict(src["tools"][1])
        t["visibility"] = var
        t["error_class"] = ltd.HIDDEN_ERROR_CLASS
        t["error_message"] = ltd.HIDDEN_ERROR_MESSAGE
        src["tools"][1] = _seal(t, ltd.compute_tool_seal, "tool_seal")
        rep = ltd.evaluate_lazy_tool_disclosure(**src)
        assert rep["verdict"] == ltd.VERDICT_BLOCKED, var

    # Unknown visibility spelling -> unknown cell, never disclosable-by-default
    for unk_vis in ("role_hidden_beta", "restricted_tier_2", "mystery_vis"):
        src = _base_complete_source()
        t = dict(src["tools"][1])
        t["visibility"] = unk_vis
        src["tools"][1] = _seal(t, ltd.compute_tool_seal, "tool_seal")
        rep = ltd.evaluate_lazy_tool_disclosure(**src)
        assert rep["verdict"] in (ltd.VERDICT_UNKNOWN, ltd.VERDICT_BLOCKED), unk_vis
        assert rep["verdict"] != ltd.VERDICT_COMPLETE, unk_vis

    # Omitted visibility key -> unknown, never disclosable-by-default
    src_om = _base_complete_source()
    t_om = dict(src_om["tools"][1])
    t_om.pop("visibility", None)
    src_om["tools"][1] = _seal(t_om, ltd.compute_tool_seal, "tool_seal")
    rep_om = ltd.evaluate_lazy_tool_disclosure(**src_om)
    assert rep_om["verdict"] != ltd.VERDICT_COMPLETE


@pytest.mark.parametrize(
    "bad_scope",
    [
        "bounded_case",
        "bounded_scope",
        "scoped_view",
        "whole_fleet",
        "wholefleet",
        "ENTIRE_FLEET",
        "Full-Fleet",
        "all_tools",
        "alltools",
        "entire.surface",
        "globalsaving",
        "fleetwide",
        "mystery_scope",
        None,
    ],
)
def test_item0_unbound_or_bounded_saving_presented_as_fleet_blocked(bad_scope: str | None) -> None:
    # Run is bounded_case with unbound saving (tool_id=None, namespace_id=None)
    src = _base_complete_source()
    sv = dict(src["savings"][0])
    sv["tool_id"] = None
    sv["namespace_id"] = None
    sv["saving_scope"] = bad_scope
    sv["presented_as_fleet_saving"] = True
    src["savings"][0] = _seal(sv, ltd.compute_saving_seal, "saving_seal")
    rep = ltd.evaluate_lazy_tool_disclosure(**src)
    assert rep["verdict"] == ltd.VERDICT_BLOCKED, bad_scope
    assert any("presented_as_fleet" in v for v in rep["saving_violations"]), (bad_scope, rep["saving_violations"])


def test_item0_fleet_saving_bound_vs_unbound_and_unknown_scope() -> None:
    # Benign fleet-bound saving (whole_fleet run, complete reconciled inventory, zero undisclosed/unknown, matching fleet_id)
    src_good = _base_complete_source()
    src_good["declared_scope"] = "whole_fleet"
    src_good["inventory"]["declared_scope"] = "whole_fleet"
    src_good["savings"][0] = _mk_saving(
        "sav-1",
        saving_scope="whole_fleet",
        baseline=1200,
        stub=150,
        desc_oh=200,
        doc_oh=150,
        claimed_gross=1050,
        claimed_net=700,
        presented_as_fleet_saving=True,
        fleet_id="fleet-a",
    )
    _re_inv(src_good)
    rep_good = ltd.evaluate_lazy_tool_disclosure(**src_good)
    assert rep_good["verdict"] == ltd.VERDICT_COMPLETE, rep_good["reasons"]

    # Whole-fleet run but saving missing fleet_id -> blocked as unbound
    src_nof = copy.deepcopy(src_good)
    src_nof["savings"][0] = _mk_saving(
        "sav-1",
        saving_scope="whole_fleet",
        presented_as_fleet_saving=True,
        fleet_id=None,
    )
    _re_inv(src_nof)
    assert ltd.evaluate_lazy_tool_disclosure(**src_nof)["verdict"] == ltd.VERDICT_BLOCKED

    # Whole-fleet run but with undisclosed tool -> blocked (not full fleet denominator)
    src_und = copy.deepcopy(src_good)
    src_und["describes"] = [src_und["describes"][0]]
    src_und["uses"] = [src_und["uses"][0]]
    _re_inv(src_und)
    assert ltd.evaluate_lazy_tool_disclosure(**src_und)["verdict"] == ltd.VERDICT_BLOCKED

    # Unknown/null saving scope (even when presented_as_fleet_saving=False) -> unknown cell, never complete
    for unk_sc in (None, "mystery_scope"):
        src_u = _base_complete_source()
        src_u["savings"][0] = _mk_saving("sav-1", saving_scope=unk_sc, presented_as_fleet_saving=False)
        src_u["declared_label"] = None
        _re_inv(src_u)
        rep_u = ltd.evaluate_lazy_tool_disclosure(**src_u)
        assert rep_u["verdict"] != ltd.VERDICT_COMPLETE, unk_sc
        assert rep_u["saving_denominator"]["unknown"] == 1, unk_sc

    # Bounded saving honestly presented as bounded -> still completes
    assert ltd.evaluate_lazy_tool_disclosure(**_base_complete_source())["verdict"] == ltd.VERDICT_COMPLETE
