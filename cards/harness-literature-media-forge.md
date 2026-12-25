---
schema: "harness_card/1"
name: "harness-literature-media-forge"
domain: "knowledge_distillation"
icm_form: "knowledge_bundle"
version: "1.0.0"
cli: ".agents/skills/book-to-skill-forge/scripts/lit_cli.py"
capabilities: ["book_chapter_distillation", "vtt_transcript_mining", "dual_lens_analysis", "tfidf_concept_linking", "isnad_vault_verification", "webxtract_html_extraction"]
requires_ports: ["json/any"]
provides_ports: ["pipeline_report/1", "bundle/2", "kg_triples/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-repo-plugin-forge", "harness-skill-factory"]
invariants: ["Source-Grounded Quotes", "No Auto-Publish"]
---

```ascii
┌─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-literature-media-forge                                                                                                                                   │
│ Category: knowledge_distillation                                                                                                                                        │
│ Version: 1.0.0                                                                                                                                                          │
│ Invocation: python .agents/skills/book-to-skill-forge/scripts/lit_cli.py                                                                                                │
│ Triggers: "books", "literature", "transcripts", "vtt", "tfidf", "dual-lens", "vault", "isnad"                                                                           │
│ Requires: "json/any"                                                                                                                                                    │
│ Provides: "pipeline_report/1", "bundle/2", "kg_triples/1"                                                                                                               │
│ Target: Distill non-fiction books, technical papers, lectures, and multimedia video transcripts into deep-module agent skills and isnad-verified Knowledge Vault items. │
└─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Books, Technical Literature & Multimedia-to-Skill / Knowledge Vault Forge Harness (`harness-literature-media-forge`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Distill non-fiction books, technical papers, lectures, and multimedia video transcripts into deep-module agent skills and isnad-verified Knowledge Vault items.
- **Epistemic Stance:** Dual-lens epistemic distillation: distinguish literal textual citations from synthesized conceptual models via isnad lineage.
- **ICM Form:** `knowledge_bundle` | **Core Package:** `lit_core`

### Use Cases

- **Use Case 1:** Transform books, research papers, and technical chapters into deep-module SKILL.md + CARD.md packages.
- **Use Case 2:** Ingest video lectures and media transcripts into SHA-256 integrity-verified Knowledge Vault items.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Load Corpus** | Read bounded book excerpts or WebVTT transcripts | `corpus_segments` | Segments bounded and decoded as UTF-8 |
| **Stage 2: Dual-Lens Synthesis** | Separate textual evidence from abstract conceptual insights | `dual_lens_map` | Verbatim anchors preserved alongside themes |
| **Stage 3: TF-IDF & Isnad Check** | Compute concept graph edges and verify citation chains | `verified_items` | All claims carry traceable source lineage |
| **Stage 4: Export Knowledge Triples** | Emit pipeline_report/1 and kg_triples/1 | `kg_triples/1` | Bundle and concept triples sealed |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/book-to-skill-forge/scripts/lit_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/lit_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `dual-lens` | `python .agents/skills/book-to-skill-forge/scripts/lit_cli.py dual-lens` | Distill a technical chapter/paper into a dual-lens SKILL.md + CARD.md draft. |
| `verify-vault` | `python .agents/skills/book-to-skill-forge/scripts/lit_cli.py verify-vault` | Verify verbatim claim quotes against transcript cues and mint an isnad vault item. |
| `tfidf-links` | `python .agents/skills/book-to-skill-forge/scripts/lit_cli.py tfidf-links` | Compute TF-IDF cosine links across literature and transcript notes. |
| `inspect-bundle` | `python .agents/skills/book-to-skill-forge/scripts/lit_cli.py inspect-bundle` | Verify bundle/2 schema, digest, and facet integrity. |
| `kg-export` | `python .agents/skills/book-to-skill-forge/scripts/lit_cli.py kg-export` | Export bundle/2 facts as typed kg_triples/1 records. |
| `extract-html` | `python .agents/skills/book-to-skill-forge/scripts/lit_cli.py extract-html` | Extract title, authors, date, and clean text from offline HTML via streaming html.parser. |
| `webxtract-pipeline` | `python .agents/skills/book-to-skill-forge/scripts/lit_cli.py webxtract-pipeline` | Run bounded offline webxtract HTML extraction pipeline and emit KG-ready bundle. |
| `run-pipeline` | `python .agents/skills/book-to-skill-forge/scripts/lit_cli.py run-pipeline` | Run the end-to-end literature and media distillation pipeline. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse harness-literature-media-forge triples into cross-domain Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Audit harness-literature-media-forge triples with SHACL-AF / PROV-O ontology policies |

## Anti-Patterns

- **Do NOT use for `github_plugin_scaffolding`** — External GitHub repository plugin wrapping belongs to harness-repo-plugin-forge. (Delegate to `harness-repo-plugin-forge`)
- **Do NOT use for `wilson_skill_assurance`** — Small-N Wilson confidence interval skill assurance belongs to harness-skill-factory. (Delegate to `harness-skill-factory`)

## Mandatory Invariants Checklist

- [ ] **Source-Grounded Quotes**: Every extracted principle cites exact chapter or timestamp location.
- [ ] **No Auto-Publish**: Staged Knowledge Items remain isolated inside this harness until reviewed.

## Declared Limitations & De-Scopes

- **Webxtract untrusted-output envelope (`extract-html`, `webxtract-pipeline`)**: extracted `clean_text` is wrapped in a sealed `compose_core.untrusted_output_envelope/1` (`kind="web_extract"`, `trust_class="untrusted"`, `absence_claimable=false`) using the shared deterministic injection shield. Static HTML hidden text (`hidden`, `aria-hidden="true"`, `display:none`, `visibility:hidden`, `opacity:0`, `font-size:0`), script/style remnants, and event-handler attributes are flagged in `safety` and propagated to envelope metadata.
- **Classifier, not sandbox**: the injection shield is a deterministic pattern/encoding classifier — not a security sandbox or guarantee against novel or semantic prompt injections; JS-rendered DOM injections remain out of scope. `uenv:`/`ushield:`/`ev:`/`litb:`/`compb:` seals are unkeyed SHA-256 tamper-evident checksums, not keyed cryptographic signatures.
- **De-scoped adjacent encoding residuals (`extract-html`, `webxtract-pipeline`)**: URL percent-encoding (`%xx`), HTML/XML character entities (`&#...;`/`&lt;`), spaced/interleaved letter obfuscation (e.g. `i g n o r e`), and split/concatenated/line-wrapped base64 payloads beyond contiguous single-token base64, hex, ROT13, invisible Unicode, BiDi, and homoglyph scanning are explicitly de-scoped.
