---
schema: "harness_card/1"
name: "harness-osint"
domain: "open_source_intelligence"
icm_form: "record_library"
version: "1.0.0"
cli: ".agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py"
capabilities: ["osint_triage", "rdap_dns_ct_recon", "media_exif_metadata", "case_custody_management", "cloud_storage_linking", "virustotal_enrichment", "ioc_enrichment_planning", "ach_hypothesis_matrix", "isnad_lineage_export", "geojson_export", "independence_aware_corroboration"]
requires_ports: ["json/any"]
provides_ports: ["pipeline_report/1", "bundle/2", "kg_triples/1", "geojson/1"]
snap_targets: ["harness-geospatial-gis", "harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-geospatial-gis", "harness-reverse-engineering"]
invariants: ["Passive & Authorized Only", "3-Valued Epistemics", "Secret & PII Redaction", "Hash-Chained Case Custody", "In-Place External Storage", "Read-Only Cross-Source Reasoning"]
---

```ascii
┌──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-osint                                                                                                                                                                                                                                                         │
│ Category: open_source_intelligence                                                                                                                                                                                                                                           │
│ Version: 1.0.0                                                                                                                                                                                                                                                               │
│ Invocation: python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py                                                                                                                                                                                         │
│ Triggers: "osint", "recon", "dns", "rdap", "exif", "ach", "isnad", "geojson"                                                                                                                                                                                                 │
│ Requires: "json/any"                                                                                                                                                                                                                                                         │
│ Provides: "pipeline_report/1", "bundle/2", "kg_triples/1", "geojson/1"                                                                                                                                                                                                       │
│ Target: Conduct passive open-source intelligence investigations across public DNS/RDAP/CT logs, web archives, multi-platform social channels, public record registries, managed cases, cloud storage links, and VirusTotal threat-intel reports with Isnad chain-of-custody. │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# OSINT Investigations, Public Record Discovery & Multi-Channel Attribution Harness (`harness-osint`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Conduct passive open-source intelligence investigations across public DNS/RDAP/CT logs, web archives, multi-platform social channels, public record registries, managed cases, cloud storage links, and VirusTotal threat-intel reports with Isnad chain-of-custody.
- **Epistemic Stance:** Passive-first, 3-valued epistemic custody: separate verified primary captures from inferred pivots; zero VirusTotal detections or missing reports never prove safety.
- **ICM Form:** `record_library` | **Core Package:** `osint_core`

### Use Cases

- **Use Case 1:** Audit public infrastructure (RDAP/DoH DNS/crt.sh CT logs/ASN), historical Wayback/RSS feeds, and offline media EXIF/XMP/PDF metadata into tamper-evident ev:<sha256> and evidence_format=2 case bundles.
- **Use Case 2:** Discover and cross-reference primary public records, social/repo channels, and video transcripts while separating verified primary sources from inferred entity-pivot hypotheses.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Case & Source Init** | Open/verify hash-chained case and validate SSRF/URI policies | `case_record` | Case custody chain and URI constraints valid |
| **Stage 2: Passive Collection** | Inspect local captures, DNS/RDAP/CT, EXIF/PDF, cloud listings, or VT reports | `sealed_envelopes` | Envelopes sealed with ev:<sha256> and redacted secrets |
| **Stage 3: Correlate & Judge** | Run cross-entity pivots, source independence, and ACH matrices | `ach_judgment` | Inferences tagged inferred=true distinct from primary evidence |
| **Stage 4: Pack & Snap Handoff** | Pack evidence_format=2 case bundles and export geojson/1 or kg_triples/1 | `kg_triples/1` | Case bundle and downstream handoff ports verified |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-case fixtures/case_manifest.json --detail full` | Emits `pipeline_report/1` |
| `triage` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py triage` | Auto-detect and analyze a local OSINT file or case directory passively. |
| `correlate` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py correlate` | Identify inferred=true entity pivot hypotheses across multiple OSINT envelopes. |
| `corroborate` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py corroborate` | Score claim corroboration by independent sources as a Subjective Logic opinion with sealed envelope, bundle/2, and kg_triples/1. |
| `bundle-pack` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py bundle-pack` | Pack multiple verified OSINT envelopes into an evidence_format=2 case bundle. |
| `bundle-inspect` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py bundle-inspect` | Verify bundle integrity and inspect or filter entries under delivery budgets. |
| `kg-export` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py kg-export` | Export Knowledge Graph triples (with provenance & inferred flags) for harness-knowledge-graph. |
| `geojson-export` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py geojson-export` | Export GeoJSON FeatureCollection of EXIF/metadata coordinates for harness-geospatial-gis. |
| `isnad-export` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py isnad-export` | Project verified sources vs hypothesis pivots into an Epistemic Isnad claim ledger. |
| `view` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py view` | Page & project collections from a saved OSINT envelope offline without reopening targets. |
| `case-card` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py case-card` | Verify integrity and render an ICM investigation Markdown card for records/. |
| `run-case` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py run-case` | Execute end-to-end passive OSINT case pipeline (triage -> resolution -> independence -> ACH -> exports). |
| `source-add` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py source-add` | Connect an external directory, drive, or synced cloud folder in place (never imports into repo). |
| `workspace-init` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py workspace-init` | Scaffold a standard external investigation layout and connect cases/ in place. |
| `source-list` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py source-list` | List connected external OSINT data sources and their mount status. |
| `source-remove` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py source-remove` | Detach a data source connection from the registry without deleting files on disk. |
| `case-create` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py case-create` | Create a persistent hash-chained OSINT investigation case inside an external source. |
| `case-list` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py case-list` | List persistent OSINT cases across connected external data sources. |
| `case-show` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py case-show` | Verify custody chain and inspect a persistent OSINT case. |
| `case-add-evidence` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py case-add-evidence` | Attach an in-place evidence reference (never copied) to a managed case. |
| `case-note` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py case-note` | Append a secret-redacted analytical note to a managed case in place. |
| `case-status` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py case-status` | Transition a case lifecycle status (open/active/paused/closed/archived) in place. |
| `case-add-entity` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py case-add-entity` | Register or deduplicate a tracked subject/entity inside an external case. |
| `case-task` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py case-task` | Add an investigative task (--title) or update task status (--task-id --status) in place. |
| `case-search` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py case-search` | Search across all connected external data sources without moving data. |
| `case-reason` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py case-reason` | Synthesize pivots, transitive clusters, timelines, and open leads across all connected sources. |
| `case-audit` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py case-audit` | Verify hash-chained custody integrity across every connected data source. |
| `case-export` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py case-export` | Export Markdown + HTML investigation dossier in place inside the case's data source. |
| `case-dashboard` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py case-dashboard` | Launch the loopback Multi-Source OSINT Case Manager browser dashboard. |
| `cloud-link` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py cloud-link` | Bind a cloud storage URI (Google Drive URL/ID, Dropbox, OneDrive, S3, GCS) onto a managed case. |
| `cloud-ingest` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py cloud-ingest` | Ingest exported cloud folder/bucket JSON listings and check public exposure posture. |
| `cloud-sync-plan` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py cloud-sync-plan` | Build a non-destructive upload/sync manifest linking a case's local artifacts to bound cloud folders. |
| `cloud-pull-gdrive` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py cloud-pull-gdrive` | Fetch read-only folder metadata via installed `gdrive readonly ls` plugin CLI into osint_core.envelope/1. |
| `vt-ingest` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py vt-ingest` | Ingest a VirusTotal v3 API or VTAI MCP JSON report into osint_core.envelope/1. |
| `ioc-enrich` | `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py ioc-enrich` | Plan deduplicated, policy-compliant VirusTotal MCP lookups from artifacts, cases, or indicators. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`geojson/1`) | `harness-geospatial-gis` | geojson-export -> audit-geojson: Artifact contains EXIF GPS coordinates |
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse OSINT entity pivots with cross-domain triples |
| `->FEEDS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Audit Isnad lineage and SHACL rules over OSINT triples |

## Anti-Patterns

- **Do NOT use for `binary_disassembly`** — Native binary/firmware disassembly and YARA/kernel forensics belong to harness-reverse-engineering. (Delegate to `harness-reverse-engineering`)
- **Do NOT use for `gis_engine_routing`** — Planetary GIS engine routing, CRS math, and live telemetry belong to harness-geospatial-gis. (Delegate to `harness-geospatial-gis`)
- **Do NOT use for `offensive_exploitation`** — Strictly refuse credential stuffing, private-account intrusion, CAPTCHA bypass, and active exploitation. (Hard Refusal)

## Mandatory Invariants Checklist

- [ ] **Passive & Authorized Only**: Default to passive offline inspection; never invent indicators for threat-intel lookups.
- [ ] **3-Valued Epistemics**: Zero VirusTotal detections or partial coverage never claims absence or safety.
- [ ] **Secret & PII Redaction**: Scrub API tokens, bearer credentials, and sensitive vCard PII before persistence.
- [ ] **Hash-Chained Case Custody**: Verify SHA-256 event custody chains across managed cases before mutation, search, or dossier export.
- [ ] **In-Place External Storage**: Connect and edit external data sources where they are stored; refuse importing or writing live case data inside the git repository.
- [ ] **Read-Only Cross-Source Reasoning**: Synthesize indicator bridges, transitive case/artifact clusters, and timelines across all connected sources in memory without mutating read-only mounts or copying data into the repo.

## Declared Limitations & De-Scopes

- **Corroboration seals (`corroborate`)**: `evitem:`, `ev:`, `case:`, and `compb:` checksums are unkeyed SHA-256 tamper-evident digests (detecting accidental edits and inconsistent re-seals), not keyed cryptographic signatures or adversarial root-of-trust guarantees.
- **Independence collapse scope**: collapses explicitly declared derivation chains (`primary`/`cites`/`syndicates`/`derived_from`), shared `origin_id`, and exact `capture_sha256` matches; undeclared syndication or paraphrased wire rewrites remain a declared residual.
- **Subjective Logic uncertainty (`u_basis`)**: `u` is derived explicitly from `prior_weight_W` plus deterministic epistemic penalties (unknown derivation, anonymous/unattributed source, stale/future/undated timestamp, unhashed capture, circular derivation cycles, conflicted units, name-match candidates, and quarantined unknown-key items); no silent fixed `u=0.40` is used. Manifest inputs cannot weaken scoring: `disconfirmation_weight >= 2.0`, `prior_weight_W >= 2.0`, `b_min >= 0.60`, `u_max <= 0.35`, and `p_max <= 0.35`. Gates evaluate `[b, b+u]` bounds with `b <= d` tie = no-pass (`UNCERTAIN`).
- **Identity vs. link separation**: `aspect="identity"` items never score the claimed link; `name_match` items are strictly `candidate_only` (`establishes_identity: false`) and never establish identity or corroborate a link.
- **Strict enums & coverage honesty**: `stance` accepts only exact lowercase `"supports"`, `"contradicts"`, or `"neutral"` (missing/typo'd stance fails closed; any unknown key anywhere in the manifest, claim, identity_claim, coverage, gate_thresholds, evidence items, or derivation objects surfaces, blocks decisive gate verdicts `ALLOW`/`REFUSE` to `UNCERTAIN`/`UNKNOWN`, and blocks `absence_claimable`). Absence of evidence or contradictions is claimable only with explicit `status="complete"`, `truncated=false`, `omitted_count=0`, `search_space_complete=true`, zero unknown keys, and zero epistemic uncertainty penalties.
- **Inert exec/prompt-override scanning**: static regex detection flags suspicious strings inside claims and evidence without executing them; novel obfuscated payloads remain a declared residual.
