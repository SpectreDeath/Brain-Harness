---
schema: "harness_card/1"
name: "harness-docs-architect"
domain: "developer_experience"
icm_form: "system_map"
version: "1.0.0"
cli: ".agents/skills/developer-docs-architect/scripts/doc_cli.py"
capabilities: ["ast_doc_sync", "diataxis_lint", "openapi_validation", "diagram_topology_check", "doc_link_audit"]
requires_ports: ["json/any"]
provides_ports: ["pipeline_report/1", "bundle/2", "kg_triples/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-arch-modernizer", "harness-context-economizer"]
invariants: ["Zero Fabricated Symbols", "Portable Relative Links"]
---

```ascii
┌────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-docs-architect                                                                                                                                              │
│ Category: developer_experience                                                                                                                                             │
│ Version: 1.0.0                                                                                                                                                             │
│ Invocation: python .agents/skills/developer-docs-architect/scripts/doc_cli.py                                                                                              │
│ Triggers: "docs", "documentation", "diataxis", "openapi", "ast", "diagrams", "mermaid"                                                                                     │
│ Requires: "json/any"                                                                                                                                                       │
│ Provides: "pipeline_report/1", "bundle/2", "kg_triples/1"                                                                                                                  │
│ Target: Synchronize live code AST symbols with developer docs, enforce Diataxis and OpenAPI/MDX link integrity, and generate validated Python Diagrams-as-Code topologies. │
└────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# AST Docs-as-Code, Diataxis & Architecture Diagrams Harness (`harness-docs-architect`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Synchronize live code AST symbols with developer docs, enforce Diataxis and OpenAPI/MDX link integrity, and generate validated Python Diagrams-as-Code topologies.
- **Epistemic Stance:** AST-grounded documentation truth: every documented symbol, CLI flag, and link must match verified source AST and disk targets.
- **ICM Form:** `system_map` | **Core Package:** `doc_core`

### Use Cases

- **Use Case 1:** Audit codebase AST drift against markdown references and lint Diataxis, OpenAPI, and MDX documentation suites.
- **Use Case 2:** Validate and render deterministic Python Diagrams-as-Code architecture topologies.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Extract AST Symbols** | Parse live Python module AST symbols and signatures | `symbol_index` | AST symbols extracted cleanly |
| **Stage 2: Lint Structure** | Classify docs by Diataxis quadrant and validate OpenAPI specs | `lint_report` | Structural and link invariants verified |
| **Stage 3: Validate Diagrams** | Check diagram specs for connected components and valid syntax | `diagram_verdict` | Diagrams pass structural verification |
| **Stage 4: Export Documentation KG** | Emit pipeline_report/1 and kg_triples/1 | `kg_triples/1` | Symbol-to-doc edges exported |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/developer-docs-architect/scripts/doc_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/doc_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `ast-sync` | `python .agents/skills/developer-docs-architect/scripts/doc_cli.py ast-sync` | Compare public AST symbols against Markdown reference docs. |
| `lint-diataxis` | `python .agents/skills/developer-docs-architect/scripts/doc_cli.py lint-diataxis` | Lint Markdown docs for Diataxis balance, heading hierarchy, links, and OpenAPI routes. |
| `validate-diagram` | `python .agents/skills/developer-docs-architect/scripts/doc_cli.py validate-diagram` | Validate declarative diagram clusters, edges, acyclicity, and Mermaid output. |
| `link-refs` | `python .agents/skills/developer-docs-architect/scripts/doc_cli.py link-refs` | Link unambiguous references in Markdown while skipping code blocks, existing links, and ambiguous IDs. |
| `inspect-bundle` | `python .agents/skills/developer-docs-architect/scripts/doc_cli.py inspect-bundle` | Verify bundle/2 schema, digest, and facet integrity. |
| `kg-export` | `python .agents/skills/developer-docs-architect/scripts/doc_cli.py kg-export` | Export bundle/2 facts as typed kg_triples/1 records. |
| `run-pipeline` | `python .agents/skills/developer-docs-architect/scripts/doc_cli.py run-pipeline` | Run the end-to-end documentation architecture pipeline. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse harness-docs-architect triples into cross-domain Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Audit harness-docs-architect triples with SHACL-AF / PROV-O ontology policies |

## Anti-Patterns

- **Do NOT use for `token_budget_pruning`** — AGENTS.md prompt token trimming belongs to harness-context-economizer. (Delegate to `harness-context-economizer`)
- **Do NOT use for `monolith_split_planning`** — Monolith code refactoring and characterization test extraction belong to harness-arch-modernizer. (Delegate to `harness-arch-modernizer`)

## Mandatory Invariants Checklist

- [ ] **Zero Fabricated Symbols**: Only document symbols verified in live AST or tool output.
- [ ] **Portable Relative Links**: Never emit absolute machine paths inside repository documentation.
