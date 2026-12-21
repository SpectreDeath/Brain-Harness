# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for .dialog reasoning, Laya entropy scoring, SHACL-AF filtering, PROV-O & bi-temporal checks."""

from __future__ import annotations

import json
from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from ont_core import (
    Budgets,
    TargetFailure,
    audit_certified_ontology,
    build_alias_bridge,
    build_provo_named_graphs,
    check_answerable,
    configure_utf8_streams,
    deliver_budgeted_result,
    emit_json,
    export_dialog_facts,
    export_knowledge_graph_triples,
    filter_triples_shacl_af,
    guarded,
    inspect_ont_bundle,
    load_facts_file,
    normalize_bitemporal_facts,
    rank_attribute_entropy,
    render_system_map_markdown,
    run_dialog_queries,
    run_ont_pipeline,
    score_laya_decision,
    verify_grounded_answer,
)
from ont_core.io_guard import bounded_read_json


@click.group(help="Formal .dialog reasoning, Laya entropy ranking, SHACL-AF policy filtering & PROV-O traces.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("query-dialog")
@click.argument("facts_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--start", "start_node", default=None)
@click.option("--target", "target_node", default=None)
@click.option("--predicate-filter", default=None, help="Traverse only edges with this predicate.")
@click.option("--exclude-pred", default="", help="Comma-separated predicates to skip during traversal.")
@click.option("--fact-only", is_flag=True, default=False, help="Skip schema taxonomy predicates (instance_of, subclass_of, domain, range).")
@click.option("--observed-only", is_flag=True, default=False, help="Traverse only observed (inferred=false) triples.")
@click.option("--min-confidence", type=float, default=0.0, show_default=True, help="Minimum triple confidence threshold.")
@click.option("--required-pred", default=None)
@click.option("--max-depth", type=int, default=6, show_default=True)
@click.option("--undirected", is_flag=True, default=False, help="Traverse reverse edges (^predicate) in addition to forward edges.")
@click.option("--export-dialog", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_query_dialog(
    facts_file: Path,
    start_node: str | None,
    target_node: str | None,
    predicate_filter: str | None,
    exclude_pred: str,
    fact_only: bool,
    observed_only: bool,
    min_confidence: float,
    required_pred: str | None,
    max_depth: int,
    undirected: bool,
    export_dialog: Path | None,
    output: Path | None,
) -> None:
    """Run cycle-safe .dialog transitive, shortest-path, negation & cardinality queries."""
    facts = load_facts_file(facts_file, budgets=Budgets())
    if export_dialog is not None:
        export_dialog.parent.mkdir(parents=True, exist_ok=True)
        export_dialog.write_text(export_dialog_facts(facts), encoding="utf-8")
    excluded = [p.strip() for p in exclude_pred.split(",") if p.strip()]
    if fact_only:
        excluded.extend(["instance_of", "subclass_of", "domain", "range"])
    env = run_dialog_queries(
        facts,
        start_node=start_node,
        target_node=target_node,
        predicate_filter=predicate_filter,
        exclude_predicates=excluded,
        observed_only=observed_only,
        min_confidence=min_confidence,
        required_predicate=required_pred,
        max_depth=max_depth,
        undirected=undirected,
        source_label=str(facts_file),
    )
    emit_json(env, output)


@cli.command("bridge-aliases")
@click.argument("facts_files", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--include-facts", is_flag=True, default=False, help="Include input facts alongside inferred same_as bridge triples.")
@click.option(
    "--nickname-table",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Optional user-editable JSON nickname table enabling uniqueness + second-predicate gated single-token bridging.",
)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_bridge_aliases(
    facts_files: tuple[Path, ...],
    include_facts: bool,
    nickname_table: Path | None,
    output: Path | None,
) -> None:
    """Infer same_as triples linking shared entity labels across multiple .dialog or kg_triples/1 files."""
    emit_json(
        build_alias_bridge(
            list(facts_files),
            include_facts=include_facts,
            nickname_table_path=nickname_table,
            budgets=Budgets(),
        ),
        output,
    )


@cli.command("rank-entropy")
@click.argument("records_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--target-attr", default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_rank_entropy(records_json: Path, target_attr: str | None, output: Path | None) -> None:
    """Rank attributes by Shannon/Laya information gain."""
    data = bounded_read_json(records_json, Budgets().max_bytes, operation="rank_entropy")
    records = data["records"] if isinstance(data, dict) else data
    tgt = target_attr or (data.get("target_attribute") if isinstance(data, dict) else None) or "label"
    emit_json(rank_attribute_entropy(records, target_attr=str(tgt), source_label=str(records_json)), output)


@cli.command("score-decision")
@click.option("--options-json", required=True)
@click.option("--logits-json", required=True)
@click.option("--temperature", type=float, default=1.0, show_default=True)
@click.option("--question-type", default="ontology_route", show_default=True)
@guarded
def cmd_score_decision(options_json: str, logits_json: str, temperature: float, question_type: str) -> None:
    """Compute Laya temperature-clamped softmax and normalized entropy confidence."""
    env = score_laya_decision(
        json.loads(options_json),
        json.loads(logits_json),
        question_type=question_type,
        temperature=temperature,
    )
    emit_json(env)


@cli.command("filter-shacl")
@click.argument("facts_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--policies-json", default="[]", show_default=True)
@click.option("--strict", is_flag=True, default=False)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_filter_shacl(facts_file: Path, policies_json: str, strict: bool, output: Path | None) -> None:
    """Apply SHACL-AF subject-IRI/predicate policy filtering to triples."""
    facts = load_facts_file(facts_file, budgets=Budgets())
    env = filter_triples_shacl_af(facts, json.loads(policies_json), open_mode=not strict, source_label=str(facts_file))
    emit_json(env, output)


@cli.command("prov-trace")
@click.argument("facts_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--question-id", default="Q-001", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_prov_trace(facts_file: Path, question_id: str, output: Path | None) -> None:
    """Build dual named-graph PROV-O trace separating observed vs. inferred claims."""
    facts = load_facts_file(facts_file, budgets=Budgets())
    emit_json(build_provo_named_graphs(facts, question_id=question_id, source_label=str(facts_file)), output)


@cli.command("normalize-temporal")
@click.argument("facts_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--reference-time", required=True)
@click.option("--as-of", default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_normalize_temporal(facts_file: Path, reference_time: str, as_of: str | None, output: Path | None) -> None:
    """Normalize bi-temporal edges, clamp future-dated timestamps & evaluate as_of."""
    facts = load_facts_file(facts_file, budgets=Budgets())
    emit_json(normalize_bitemporal_facts(facts, reference_time=reference_time, as_of=as_of, source_label=str(facts_file)), output)


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_inspect_bundle(bundle_file: Path, output: Path | None) -> None:
    """Inspect and verify an ont_core.bundle/2 file."""
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_ont_bundle(bundle, verify=True), output)


@cli.command("kg-export")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_kg_export(bundle_file: Path, output: Path | None) -> None:
    """Export ont_core.kg_triples/1 triples for harness-knowledge-graph."""
    payload = bounded_read_json(bundle_file, Budgets().max_bytes, operation="kg_export")
    emit_json(export_knowledge_graph_triples(payload), output)


@cli.command("audit-ontology")
@click.argument("ontology_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--schema-json", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Optional observed table->columns JSON for schema drift checks.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_audit_ontology(ontology_file: Path, schema_json: Path | None, output: Path | None) -> None:
    """Audit Minimum Viable Ontology owners, conflicting metric definitions & schema drift."""
    spec = bounded_read_json(ontology_file, Budgets().max_bytes, operation="audit_ontology")
    obs = bounded_read_json(schema_json, Budgets().max_bytes, operation="audit_ontology_schema") if schema_json else None
    emit_json(audit_certified_ontology(spec, observed_columns=obs, source_label=str(ontology_file)), output)


@cli.command("check-answerable")
@click.argument("ontology_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--question", required=True, help="Natural-language analytical question to gate before SQL/graph execution.")
@click.option("--require-term", multiple=True, help="Explicit metric/concept term that must be backed by the certified ontology.")
@click.option("--schema-json", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None)
@click.option("--propose-action", default=None, help="Optional typed Kinetic action_id to emit as action_proposal/1.")
@click.option("--caller", default="ontology-agent", show_default=True)
@click.option("--caller-perm", multiple=True, help="Caller permission scopes forwarded on action_proposal/1.")
@click.option("--action-params-json", default="{}", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_check_answerable(
    ontology_file: Path,
    question: str,
    require_term: tuple[str, ...],
    schema_json: Path | None,
    propose_action: str | None,
    caller: str,
    caller_perm: tuple[str, ...],
    action_params_json: str,
    output: Path | None,
) -> None:
    """Refuse queries whose business terms or columns lack certified ontology backing."""
    spec = bounded_read_json(ontology_file, Budgets().max_bytes, operation="check_answerable")
    obs = bounded_read_json(schema_json, Budgets().max_bytes, operation="check_answerable_schema") if schema_json else None
    emit_json(
        check_answerable(
            question,
            spec,
            required_terms=list(require_term) if require_term else None,
            observed_columns=obs,
            source_label=str(ontology_file),
            propose_action=propose_action,
            caller=caller,
            caller_permissions=list(caller_perm) if caller_perm else None,
            action_params=json.loads(action_params_json) if action_params_json else None,
        ),
        output,
    )


@cli.command("verify-answer")
@click.argument("payload_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_verify_answer(payload_json: Path, output: Path | None) -> None:
    """Verify post-execution answer grounding, join fanout risk & truncation honesty."""
    doc = bounded_read_json(payload_json, Budgets().max_bytes, operation="verify_answer")
    if not isinstance(doc, dict) or "answer_text" not in doc or "rows" not in doc:
        raise TargetFailure("malformed", "verify-answer JSON must contain 'answer_text' and 'rows'", operation="verify_answer")
    emit_json(
        verify_grounded_answer(
            str(doc["answer_text"]),
            doc["rows"],
            sql=doc.get("sql"),
            truncated=bool(doc.get("truncated", False)),
            join_key_stats=doc.get("join_key_stats"),
            evidence_state=str(doc.get("evidence_state") or "observed"),
            question=str(doc.get("question") or ""),
            source_label=str(payload_json),
        ),
        output,
    )


@cli.command("run-pipeline")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("--card-out", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_run_pipeline(manifest: Path, detail: str, card_out: Path | None, output: Path | None) -> None:
    """Run the end-to-end ontology-spider reasoning pipeline on a manifest."""
    report = run_ont_pipeline(manifest, budgets=Budgets())
    if card_out is not None:
        card_out.parent.mkdir(parents=True, exist_ok=True)
        card_out.write_text(render_system_map_markdown(report), encoding="utf-8")
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
