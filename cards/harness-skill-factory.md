---
schema: "harness_card/1"
name: "harness-skill-factory"
domain: "meta_skills"
icm_form: "pipeline"
version: "1.0.0"
cli: ".agents/skills/skill-eval-assurance-runner/scripts/skf_cli.py"
capabilities: ["wilson_skill_assurance", "skill_md_linting", "card_md_validation", "skill_scaffolding_dryrun", "uplift_evaluation"]
requires_ports: ["json/any"]
provides_ports: ["pipeline_report/1", "bundle/2", "kg_triples/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-data-lakehouse", "harness-reverse-engineering"]
invariants: ["Evidence-Backed Skills", "No Silent Prime Edits"]
---

```ascii
┌────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-skill-factory                                                                                           │
│ Category: meta_skills                                                                                                  │
│ Version: 1.0.0                                                                                                         │
│ Invocation: python .agents/skills/skill-eval-assurance-runner/scripts/skf_cli.py                                       │
│ Triggers: "skills", "skill-md", "card-md", "wilson", "uplift", "assurance", "scaffold"                                 │
│ Requires: "json/any"                                                                                                   │
│ Provides: "pipeline_report/1", "bundle/2", "kg_triples/1"                                                              │
│ Target: Design, scaffold, and statistically assure new deep-module agent skills before proposing admission into Prime. │
└────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Skill Authoring & Statistical Assurance Harness (`harness-skill-factory`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Design, scaffold, and statistically assure new deep-module agent skills before proposing admission into Prime.
- **Epistemic Stance:** Statistical uplift assurance: pair deterministic SKILL.md / Rule 37 CARD.md linting with small-N Wilson confidence intervals.
- **ICM Form:** `pipeline` | **Core Package:** `skf_core`

### Use Cases

- **Use Case 1:** Author new SKILL.md and companion CARD.md artifacts through staged ICM contracts and Wilson CI checks.
- **Use Case 2:** Validate existing skill frontmatter budgets and negative boundaries prior to PR review.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Lint Skill & Card** | Verify YAML frontmatter, Rule 37 ASCII box, and progressive disclosure | `lint_report` | Zero structural or link errors |
| **Stage 2: Dry-Run Scaffold** | Validate skill directory layout and deep-module script structure | `scaffold_verdict` | Directory layout passes dry-run checks |
| **Stage 3: Wilson Assurance** | Compute binomial confidence intervals across benchmark trials | `assurance_verdict` | Statistically sound pass^k bounds recorded |
| **Stage 4: Export Meta-Skill KG** | Emit pipeline_report/1 and kg_triples/1 | `kg_triples/1` | Skill assurance lineage sealed |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/skill-eval-assurance-runner/scripts/skf_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/skf_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `lint-skill` | `python .agents/skills/skill-eval-assurance-runner/scripts/skf_cli.py lint-skill` | Lint SKILL.md frontmatter, negative boundaries, line/char budgets, and CARD.md pipes. |
| `wilson-eval` | `python .agents/skills/skill-eval-assurance-runner/scripts/skf_cli.py wilson-eval` | Compute exact 95% Wilson CIs and uplift assurance gate between baseline & candidate trials. |
| `scaffold-dryrun` | `python .agents/skills/skill-eval-assurance-runner/scripts/skf_cli.py scaffold-dryrun` | Render deterministic SKILL.md and CARD.md drafts from a JSON spec without writing files. |
| `inspect-bundle` | `python .agents/skills/skill-eval-assurance-runner/scripts/skf_cli.py inspect-bundle` | Verify bundle/2 schema, digest, and facet integrity. |
| `kg-export` | `python .agents/skills/skill-eval-assurance-runner/scripts/skf_cli.py kg-export` | Export bundle/2 facts as typed kg_triples/1 records. |
| `run-pipeline` | `python .agents/skills/skill-eval-assurance-runner/scripts/skf_cli.py run-pipeline` | Run the end-to-end skill-factory assurance pipeline. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse harness-skill-factory triples into cross-domain Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Audit harness-skill-factory triples with SHACL-AF / PROV-O ontology policies |

## Anti-Patterns

- **Do NOT use for `binary_disassembly`** — Binary reverse engineering belongs to harness-reverse-engineering. (Delegate to `harness-reverse-engineering`)
- **Do NOT use for `data_contract_validation`** — Database schema and medallion pipelines belong to harness-data-lakehouse. (Delegate to `harness-data-lakehouse`)

## Mandatory Invariants Checklist

- [ ] **Evidence-Backed Skills**: Every generated skill must include executable verification criteria.
- [ ] **No Silent Prime Edits**: Keep candidate skills isolated until explicit Prime adoption.
