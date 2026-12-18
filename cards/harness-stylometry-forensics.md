---
schema: "harness_card/1"
name: "harness-stylometry-forensics"
domain: "linguistic_and_stylometric_forensics"
icm_form: "record_library"
version: "1.0.0"
cli: ".agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py"
capabilities: ["linguistic_fingerprinting", "authorship_attribution_stylometry", "rolling_delta_shift_detection", "impostors_authorship_verification", "statistical_watermark_decoding", "epistemic_veracity_scoring", "rhetorical_contradiction_audit"]
requires_ports: ["records/1", "json/any"]
provides_ports: ["pipeline_report/1", "envelope/1", "bundle/2", "kg_triples/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-ontology-spider", "harness-osint", "harness-reverse-engineering"]
invariants: ["Probabilistic Attribution Only", "Offline & Zero Side Effects", "Real Reference Corpora"]
---

```ascii
┌──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-stylometry-forensics                                                                                                                                                                                                                                      │
│ Category: linguistic_and_stylometric_forensics                                                                                                                                                                                                                           │
│ Version: 1.0.0                                                                                                                                                                                                                                                           │
│ Invocation: python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py                                                                                                                                                                                  │
│ Triggers: "stylometry", "authorship", "forensics", "watermark", "rhetoric", "veracity", "linguistics", "contradiction"                                                                                                                                                   │
│ Requires: "records/1", "json/any"                                                                                                                                                                                                                                        │
│ Provides: "pipeline_report/1", "envelope/1", "bundle/2", "kg_triples/1"                                                                                                                                                                                                  │
│ Target: Execute pure-stdlib linguistic fingerprinting, probabilistic authorship attribution (Chi-squared, Rolling Delta, Zeta, seeded Impostors), invisible Unicode and Z-score watermark decoding, NTS epistemic veracity scoring, and rhetorical contradiction audits. │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Stylometric Authorship, Watermark & Rhetorical Veracity Forensics Harness (`harness-stylometry-forensics`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Execute pure-stdlib linguistic fingerprinting, probabilistic authorship attribution (Chi-squared, Rolling Delta, Zeta, seeded Impostors), invisible Unicode and Z-score watermark decoding, NTS epistemic veracity scoring, and rhetorical contradiction audits.
- **Epistemic Stance:** Probabilistic linguistic forensics: report confidence margins, corpus sizes, and explicit coverage limits; never overclaim definitive authorship from short or uncalibrated samples.
- **ICM Form:** `record_library` | **Core Package:** `stylo_core`

### Use Cases

- **Use Case 1:** Fingerprint unknown prose or `records/1` payloads, rank candidate authors with Chi-squared + Craig Zeta contrast, detect mid-document ghostwriting shifts via Rolling Delta, and verify claimed authorship with the seeded Impostors Method.
- **Use Case 2:** Screen documents for invisible zero-width/bidi Unicode watermarks, low-burstiness synthetic prose (NTS + SDA model-family vectors), deceptive rhetorical qualifiers, and internal claim contradictions before fusing findings into `harness-knowledge-graph`.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Fingerprint & Ingest** | Load bounded text or records/1 inputs and extract syntactic/Mendenhall linguistic fingerprints | `fingerprint_envelope` | Bounded UTF-8 text tokenized and sealed with ev:<sha256> |
| **Stage 2: Stylometric Attribution** | Run Chi-squared ranking, Craig Zeta contrast, Rolling Delta shift scan & seeded Impostors | `stylometry_envelope` | Real reference corpora evaluated with explicit confidence margins |
| **Stage 3: Watermark, Veracity & Rhetoric** | Scan invisible Unicode watermarks, compute NTS/SDA veracity, and audit claim contradictions | `veracity_rhetoric_envelopes` | Heuristic vs deterministic signals separated with bounded claim coverage |
| **Stage 4: Pack Bundle & Export KG** | Seal stylo_core.bundle/2 and export stylo_core.kg_triples/1 | `kg_triples/1` | stylob:<sha256> bundle and ev:<sha256>-provenanced triples verified |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/stylo_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `fingerprint` | `python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py fingerprint` | Extract syntactic, lexical, punctuation & Mendenhall linguistic fingerprint. |
| `compare-authors` | `python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py compare-authors` | Rank candidate authors via Kilgariff Chi-squared distance, fingerprint cosine & Craig Zeta. |
| `rolling-delta` | `python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py rolling-delta` | Detect mid-document authorship shifts & stylistic volatility with Rolling Delta. |
| `zeta-contrast` | `python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py zeta-contrast` | Compute Craig's Zeta preferred/avoided lexical markers between two author text lists. |
| `verify-impostors` | `python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py verify-impostors` | Verify claimed authorship using the deterministic seeded Impostors Method. |
| `scan-watermarks` | `python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py scan-watermarks` | Detect invisible Unicode markers and statistical token Z-score watermark signals. |
| `audit-veracity` | `python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py audit-veracity` | Compute Normalized Trust Score (entropy/burstiness/vault) & SDA model-family match. |
| `audit-rhetoric` | `python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py audit-rhetoric` | Audit emphatic qualifiers, non-contracted denials, risk lexicons & claim contradictions. |
| `ingest-records` | `python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py ingest-records` | Ingest a typed records/1 payload and run fingerprint, watermark, veracity & rhetoric audit. |
| `analyze-json` | `python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py analyze-json` | Execute single-pass analysis from an AnalysisRequest JSON spec file or '-' stdin. |
| `inspect-bundle` | `python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py inspect-bundle` | Inspect and verify SHA-256 integrity of a stylo_core.bundle/2 file. |
| `kg-export` | `python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py kg-export` | Export stylo_core.kg_triples/1 triples for harness-knowledge-graph. |
| `run-pipeline` | `python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py run-pipeline` | Run the end-to-end stylometry, watermark, veracity & rhetorical forensics pipeline. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: kg-export -> fuse: Fuse authorship, watermark, veracity & contradiction triples into Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: kg-export -> query-dialog: Audit stylometric provenance & epistemic hypotheses with SHACL-AF / PROV-O |
| `<-FEEDS` (`records/1`) | `harness-portal-hub` | Audit ingested records for linguistic, watermark & veracity anomalies |

## Anti-Patterns

- **Do NOT use for `binary_disassembly`** — Native ELF/PE/APK/firmware binary dissection and YARA triage belong to harness-reverse-engineering. (Delegate to `harness-reverse-engineering`)
- **Do NOT use for `rdap_dns_ct_recon`** — Passive DNS/RDAP/EXIF reconnaissance and VirusTotal OSINT case custody belong to harness-osint. (Delegate to `harness-osint`)
- **Do NOT use for `formal_dialog_closure`** — Formal SWI-Prolog .dialog transitive closures and SHACL-AF policy checks belong to harness-ontology-spider. (Delegate to `harness-ontology-spider`)

## Mandatory Invariants Checklist

- [ ] **Probabilistic Attribution Only**: Report Chi-squared distances, confidence margins, and sample token counts; never assert definitive authorship from short (<150 tokens) or uncalibrated samples.
- [ ] **Offline & Zero Side Effects**: Execute 100% offline using pure Python stdlib without network downloads or side-effect CWD log files.
- [ ] **Real Reference Corpora**: Require non-empty candidate and impostor corpora for attribution checks; never synthesize dummy placeholder vocabularies.
