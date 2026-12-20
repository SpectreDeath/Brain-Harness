---
schema: "harness_card/1"
name: "harness-repo-distiller"
domain: "knowledge_distillation"
icm_form: "knowledge_bundle"
version: "1.0.0"
cli: ".agents/skills/repo-triad-forge/scripts/distill_cli.py"
capabilities: ["verbatim_quote_verification", "trajectory_harvesting", "knowledge_item_staging", "isnad_source_anchoring"]
requires_ports: ["json/any"]
provides_ports: ["pipeline_report/1", "bundle/2", "kg_triples/1", "envelope/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-cloud-k8s", "harness-security-forensics"]
invariants: ["Zero Unverified Quotes", "Staged Adoption Only"]
---

```ascii
┌────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-repo-distiller                                                                                                                                                          │
│ Category: knowledge_distillation                                                                                                                                                       │
│ Version: 1.0.0                                                                                                                                                                         │
│ Invocation: python .agents/skills/repo-triad-forge/scripts/distill_cli.py                                                                                                              │
│ Triggers: "distill", "quotes", "verbatim", "trajectory", "knowledge-item", "staging", "isnad"                                                                                          │
│ Requires: "json/any"                                                                                                                                                                   │
│ Provides: "pipeline_report/1", "bundle/2", "kg_triples/1", "envelope/1"                                                                                                                │
│ Target: Ingest external repositories and session trajectories in isolation, verifying verbatim quotes against raw sources and staging dual-file Knowledge Items for reviewed adoption. │
└────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Repository & Trajectory Distiller Harness (`harness-repo-distiller`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Ingest external repositories and session trajectories in isolation, verifying verbatim quotes against raw sources and staging dual-file Knowledge Items for reviewed adoption.
- **Epistemic Stance:** Verbatim-verified distillation: every Knowledge Item quote is hash-checked against raw source spans before staging.
- **ICM Form:** `knowledge_bundle` | **Core Package:** `distill_core`

### Use Cases

- **Use Case 1:** Inspect an external GitHub repository in isolation, capture verbatim raw excerpts under sources/raw/, verify quotes with harness icm quotes, and stage dual-file KIs via harness spawn propose.
- **Use Case 2:** Mine recorded execution trajectories or session artifacts into candidate skill briefs and isnad-audited concept notes without loading all Prime workspace skills.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Ingest Sources** | Read repository sources or conversation trajectories boundedly | `source_index` | Sources hashed and confined to workspace |
| **Stage 2: Verify Quotes** | Match candidate citations byte-for-byte against raw spans | `verified_quotes` | 100% quote match ratio verified |
| **Stage 3: Stage Knowledge Items** | Render dual-file KI metadata + content locally | `staged_kis` | Staged inside local records without Brain writes |
| **Stage 4: Export Provenance** | Emit pipeline_report/1 and kg_triples/1 | `kg_triples/1` | Quote-to-KI lineage triples sealed |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/repo-triad-forge/scripts/distill_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/distill_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `verify-quotes` | `python .agents/skills/repo-triad-forge/scripts/distill_cli.py verify-quotes` | Verify exact character offsets for cited repo quotes under raw_dir. |
| `harvest-trajectory` | `python .agents/skills/repo-triad-forge/scripts/distill_cli.py harvest-trajectory` | Extract failing->recovered motifs via overlapping k-step trajectory indexing. |
| `stage-ki` | `python .agents/skills/repo-triad-forge/scripts/distill_cli.py stage-ki` | Stage dual-file KI (.md narrative + .meta.json) payload in memory for human review. |
| `inspect-bundle` | `python .agents/skills/repo-triad-forge/scripts/distill_cli.py inspect-bundle` | Verify bundle/2 schema, digest, and facet integrity. |
| `kg-export` | `python .agents/skills/repo-triad-forge/scripts/distill_cli.py kg-export` | Export bundle/2 facts as typed kg_triples/1 records. |
| `run-pipeline` | `python .agents/skills/repo-triad-forge/scripts/distill_cli.py run-pipeline` | Run the end-to-end repository and trajectory distillation pipeline. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse harness-repo-distiller triples into cross-domain Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Audit harness-repo-distiller triples with SHACL-AF / PROV-O ontology policies |

## Anti-Patterns

- **Do NOT use for `k8s_rbac_audit`** — Kubernetes cluster auditing belongs to harness-cloud-k8s. (Delegate to `harness-cloud-k8s`)
- **Do NOT use for `network_forensics`** — Network forensics and security vulnerability review belong to harness-security-forensics. (Delegate to `harness-security-forensics`)

## Mandatory Invariants Checklist

- [ ] **Zero Unverified Quotes**: Never stage a Knowledge Item with fabricated or misquoted source text.
- [ ] **Staged Adoption Only**: Never write directly into Prime .harness/knowledge/.
