# CLI Reference: `harness-ontology-spider`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

Entrypoint script: `.agents/skills/ontology-spider/scripts/ont_cli.py`

## Commands

| Command | Purpose |
|---|---|
| `query-dialog <FACTS_FILE> [--undirected] [--predicate-filter PRED] [--exclude-pred CSV] [--fact-only] [--observed-only] [--min-confidence FLOAT]` | Execute cycle-safe `.dialog` transitive closure, shortest path, schema/confidence filtering, closed-world negation & cardinality checks. |
| `bridge-aliases <FACTS_FILES...> [--include-facts]` | Infer `same_as` bridge triples (`inferred: true`) linking shared entity labels across `.dialog` and `kg_triples/1` files. |
| `rank-entropy <RECORDS_JSON>` | Rank attributes by Shannon/Laya information gain relative to a target attribute. |
| `score-decision --options-json ... --logits-json ...` | Compute temperature-clamped softmax, normalized entropy confidence & head-budgeting. |
| `filter-shacl <FACTS_FILE>` | Apply SHACL-AF subject-IRI/predicate policies with open-mode or `--strict` fallback. |
| `prov-trace <FACTS_FILE>` | Emit dual named-graph PROV-O trace separating observed vs. inferred claims. |
| `normalize-temporal <FACTS_FILE>` | Normalize bi-temporal edges, clamp future timestamps & slice at `--as-of`. |
| `inspect-bundle <BUNDLE>` | Verify `bundle_id` and per-envelope `evidence_id` integrity on `ont_core.bundle/2`. |
| `kg-export <BUNDLE_OR_ENV>` | Export `ont_core.kg_triples/1` triples for `harness-knowledge-graph`. |
| `audit-ontology <ONTOLOGY_FILE> [--schema-json PATH]` | Audit Minimum Viable Ontology owners, conflicting metric definitions & schema drift. |
| `check-answerable <ONTOLOGY_FILE> --question TEXT [--require-term TERM] [--propose-action ID]` | Pre-flight semantic gate returning `ANSWERABLE` or `UNANSWERABLE_REFUSE` and optionally emitting `ont_core.action_proposal/1`. |
| `verify-answer <PAYLOAD_JSON>` | Post-execution verifier checking answer numeric grounding, `JOIN` fanout risk (`distinct_ratio < 0.95`), truncation overclaims & epistemic state separation. |
| `run-pipeline <MANIFEST>` | Run end-to-end `.dialog`, entropy, SHACL-AF, PROV-O, bi-temporal & bundle pipeline. |
