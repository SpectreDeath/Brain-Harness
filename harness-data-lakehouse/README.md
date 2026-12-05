# Lakehouse & Analytical SQL Reporting Harness (`harness-data-lakehouse`)

## Mission

Govern Medallion data contracts, BigQuery augmented analytics, and declarative SQL reporting DAGs cleanly across analytical pipelines.

## Use Cases

- **Use Case 1:** Draft Open Data Contracts and BigQuery anomaly/attribution TVF queries in staged verification pipelines.
- **Use Case 2:** Execute declarative reporting DAG checks over structured tabular feeds.

## Out of Scope

- Do NOT use for Live production OLTP mutations without dry-run gates
- Do NOT use for Low-level binary disassembly or K8s pod RBAC hardening

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `c1fa37b` |
| Spawn ID | `spawn_harness-data-lakehouse_d5f4dc4b` |
| Graph Source | `cluster_10_bigquery_augmented_analytics (cohesion=0.25, bridges=1)` |
| ICM Form | `pipeline` |

## Quick Start

Run from this harness directory (or via Prime's `.venv\Scripts\harness.exe` if not on PATH):

```powershell
harness dock inspect .
harness dock run harness-data-lakehouse validate
harness dock run harness-data-lakehouse audit-docs
harness dock run harness-data-lakehouse icm-audit
harness dock run harness-data-lakehouse icm-links
harness icm audit .
harness icm links .
```

Without an activated venv, standalone doc verification also runs directly via `python _tools/audit_docs.py`.

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `icm-workspace-architect` | [SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md) | [CARD.md](.agents/skills/icm-workspace-architect/CARD.md) |
| `bigquery-augmented-analytics` | [SKILL.md](.agents/skills/bigquery-augmented-analytics/SKILL.md) | [CARD.md](.agents/skills/bigquery-augmented-analytics/CARD.md) |
| `data-management-architect` | [SKILL.md](.agents/skills/data-management-architect/SKILL.md) | [CARD.md](.agents/skills/data-management-architect/CARD.md) |
| `garf-reporting-architect` | [SKILL.md](.agents/skills/garf-reporting-architect/SKILL.md) | [CARD.md](.agents/skills/garf-reporting-architect/CARD.md) |
| `paperless-document-pipeline` | [SKILL.md](.agents/skills/paperless-document-pipeline/SKILL.md) | [CARD.md](.agents/skills/paperless-document-pipeline/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki_garf_reporting_engine` | Google Garf Declarative SQL Reporting & Multi-Destination Data Pipeline Architecture | `data_engineering` | `VERIFIED` |
| `ki_solla_contract_first_medallion_lakehouse` | Open Data Contracts and Contract-First Medallion Lakehouse Engineering | `data_engineering` | `VERIFIED` |
| `ki-hf-datasets-arrow-streaming` | PyArrow Memory-Mapped Zero-Copy Execution, Lazy Generator Streaming & xxhash Deterministic Caching in Hugging Face Datasets | `data_engineering` | `VERIFIED` |
| `ki_solla_dikw_data_asset_continuum` | The DIKW Pyramid & Data Lifecycle Asset Progression | `data_engineering` | `VERIFIED` |
| `ki_agentwikis_governance` | AgentWikis Corpus Architecture, Trust Semantics & Data Governance | `memory_and_epistemics/integration` | `VERIFIED` |
| `ki_audit_20260908_07` | Delta Innovation Summary — 8 Novel Architectural Patterns | `security_and_forensics` | `VERIFIED` |
