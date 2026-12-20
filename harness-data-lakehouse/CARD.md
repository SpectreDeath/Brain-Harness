---
schema: "harness_card/1"
name: "harness-data-lakehouse"
domain: "data_engineering"
icm_form: "pipeline"
version: "1.0.0"
cli: ".agents/skills/data-management-architect/scripts/lake_cli.py"
capabilities: ["data_contract_validation", "tabular_profiling", "medallion_pipeline", "sql_dag_verification", "pii_column_detection"]
requires_ports: ["records/1", "json/any"]
provides_ports: ["pipeline_report/1", "bundle/2", "kg_triples/1", "envelope/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-cloud-k8s", "harness-reverse-engineering"]
invariants: ["No Live OLTP Mutation", "PII Governance"]
---

```ascii
┌────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-data-lakehouse                                                                                                                  │
│ Category: data_engineering                                                                                                                     │
│ Version: 1.0.0                                                                                                                                 │
│ Invocation: python .agents/skills/data-management-architect/scripts/lake_cli.py                                                                │
│ Triggers: "data", "contracts", "medallion", "sql", "dag", "golden-record", "lakehouse", "pii"                                                  │
│ Requires: "records/1", "json/any"                                                                                                              │
│ Provides: "pipeline_report/1", "bundle/2", "kg_triples/1", "envelope/1"                                                                        │
│ Target: Govern Medallion data contracts, BigQuery augmented analytics, and declarative SQL reporting DAGs cleanly across analytical pipelines. │
└────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Lakehouse & Analytical SQL Reporting Harness (`harness-data-lakehouse`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Govern Medallion data contracts, BigQuery augmented analytics, and declarative SQL reporting DAGs cleanly across analytical pipelines.
- **Epistemic Stance:** Schema-first data quality: enforce explicit data contracts, grain checks, and PII redaction across Bronze/Silver/Gold stages.
- **ICM Form:** `pipeline` | **Core Package:** `lake_core`

### Use Cases

- **Use Case 1:** Draft Open Data Contracts and BigQuery anomaly/attribution TVF queries in staged verification pipelines.
- **Use Case 2:** Execute declarative reporting DAG checks over structured tabular feeds.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Validate Contracts** | Verify dataset schema, types, and PII flags | `contract_verdict` | Schema contract assertions checked |
| **Stage 2: Profile Corpus** | Compute bounded cardinality, null rates, and golden records | `dataset_profile` | Bounded profiling completes within max_records |
| **Stage 3: Verify SQL DAG** | Check GARF/SQL dependency ordering and acyclicity | `dag_audit` | SQL DAG acyclic with valid upstream grains |
| **Stage 4: Export Triples** | Emit pipeline_report/1 and kg_triples/1 | `kg_triples/1` | Data lineage triples sealed |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/data-management-architect/scripts/lake_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/lake_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `validate-contract` | `python .agents/skills/data-management-architect/scripts/lake_cli.py validate-contract` | Validate Open Data Contract schema, SLA, and optional CSV rows. |
| `infer-schema` | `python .agents/skills/data-management-architect/scripts/lake_cli.py infer-schema` | Infer an Open Data Contract schema and logical types from CSV or JSONL rows. |
| `diff-contracts` | `python .agents/skills/data-management-architect/scripts/lake_cli.py diff-contracts` | Compare two Open Data Contracts and classify breaking vs non-breaking schema drift. |
| `discover-fks` | `python .agents/skills/data-management-architect/scripts/lake_cli.py discover-fks` | Discover value-confirmed semantic foreign keys with dense-integer coincidence guards. |
| `merge-contract` | `python .agents/skills/data-management-architect/scripts/lake_cli.py merge-contract` | Refresh physical schema fields while preserving human-curated metadata fields. |
| `profile-dataset` | `python .agents/skills/data-management-architect/scripts/lake_cli.py profile-dataset` | Profile CSV/JSONL Medallion completeness and golden-record deduplication. |
| `verify-dag` | `python .agents/skills/data-management-architect/scripts/lake_cli.py verify-dag` | Verify declarative SQL reporting DAG lineage, acyclicity, and DDL safety. |
| `inspect-bundle` | `python .agents/skills/data-management-architect/scripts/lake_cli.py inspect-bundle` | Verify bundle/2 schema, digest, and facet integrity. |
| `kg-export` | `python .agents/skills/data-management-architect/scripts/lake_cli.py kg-export` | Export bundle/2 facts as typed kg_triples/1 records. |
| `run-pipeline` | `python .agents/skills/data-management-architect/scripts/lake_cli.py run-pipeline` | Run the end-to-end data lakehouse verification pipeline. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse harness-data-lakehouse triples into cross-domain Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Audit harness-data-lakehouse triples with SHACL-AF / PROV-O ontology policies |

## Anti-Patterns

- **Do NOT use for `binary_disassembly`** — Low-level binary disassembly belongs to harness-reverse-engineering. (Delegate to `harness-reverse-engineering`)
- **Do NOT use for `k8s_rbac_audit`** — Kubernetes pod and RBAC hardening belong to harness-cloud-k8s. (Delegate to `harness-cloud-k8s`)

## Mandatory Invariants Checklist

- [ ] **No Live OLTP Mutation**: Never execute mutating SQL/warehouse writes without dry-run gates.
- [ ] **PII Governance**: Flag sensitive columns explicitly in contract outputs.
