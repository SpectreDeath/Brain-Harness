# Architecture & Invariants: `harness-osint`

Links: [README](../README.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

## 1. Deep-Module Layered Topology

`harness-osint` separates **ICM case governance & Brain skills** from **pure-stdlib OSINT parsing, collection, and analytical synthesis** through `_tools/osint_core/`:

1. **Skill CLI Adapters (`.agents/skills/agent-reach-browser-bridge/scripts/`)** — Thin `click` wrappers (`osint_triage.py`, `osint_infra.py`, `osint_media_archive.py`, `osint_entities.py`, `osint_records.py`, `osint_comms.py`) handling flags, UTF-8 Windows console streams (`configure_utf8_streams`), `@guarded` structured JSON error emission, and delivery byte-budgeting.
2. **Core OSINT Seam (`_tools/osint_core/`)** — Pure Python 3.11+ standard library modules with **zero `harness.*` imports** and **zero third-party runtime dependencies**, organized strictly by acyclic layer rank:
   - **Layer 0 (Foundation):** `io_guard.py` (SSRF/DNS/redirect validation, disk HTTP cache, redaction), `envelope.py` (sealed `source_provenance`, `evidence_id`)
   - **Layer 1 (Domain Adapters):**
     - `infra_recon.py` (RDAP, DoH DNS/SPF/CAA/BIMI, CT logs, web trackers)
     - `infra_tls_asn.py` (RIPEstat ASN/BGP/PTR, pure-stdlib X.509 DER/PEM/TLS parser)
     - `archive_media.py` (Wayback CDX, GDELT/RSS/Atom, JPEG EXIF/GPS/XMP, PNG chunks, PDF UTF-16BE/XMP, OOXML/ODF metadata)
     - `dev_attrib.py` (GitHub, PyPI, npm)
     - `public_records.py` (SEC EDGAR, GLEIF LEI, OpenSanctions/FollowTheMoney)
     - `public_power.py` (USAspending awards, ProPublica IRS 990, CourtListener RECAP/dockets, FEC & LDA lobbying)
     - `tabular_scout.py` (streaming CSV/TSV/JSONL bounded profiling, type inference & indicator extraction)
     - `transcript_intel.py` (YouTube Transcript Fetcher JSON, WebVTT, SRT timestamped speaker/entity mining)
     - `comms_forensics.py` (RFC 5322 email headers-only hop chain & SPF/DKIM/DMARC, RFC 4880 ASCII-armored PGP v4 keys)
   - **Layer 2 (Pivot & Judgment Primitives):**
     - `entity_pivots.py` (12-platform handle extraction, public vs. non-public IPv4 split, `inferred: true` cross-envelope pivots)
     - `provenance_eval.py` (Tier 1–3 classification, effective independent source count, wire/syndication circular reporting risk)
     - `ach_matrix.py` (Analysis of Competing Hypotheses matrix weighting disconfirming evidence `-2` vs. consistent `+1`)
     - `corroboration.py` (independence-aware multi-source corroboration with iterative cycle-safe derivation graph, Subjective Logic `opinion/1` `(b,d,u,a)` & `[b, b+u]` bounds, explicit `u_basis`, identity-vs-link separation, tamper/re-seal detection, inert exec/prompt-override scanning, and complete-coverage absence gating)
   - **Layer 3 (Clustering, Interchange, Case Lifecycle & Case Bundles):**
     - `entity_resolution.py` (transitive alias normalization + registry/network ID clustering preserving `raw_names` vs. `inferred: true` canonical keys)
     - `osint_bridges.py` (`ReachEnvelope` v1 & `discovery-index-scout` adapters, `diff_osint_snapshots`)
     - `case_bundle.py` (`evidence_format: 2` bundles, `view` paging, `render_case_record_markdown`, KG/GeoJSON/Isnad exports)
     - `case_manager.py` (persistent in-place hash-chained external case ledger + multi-source registry: connect/detach external folders without importing into the repo, read-only vs read-write enforcement, entities, tasks, federated search, fleet audit, dossier export + in-source `_records/` sync, redacted notes & status state machine)
   - **Layer 4–5 (Cloud Storage, Threat Intelligence, Triage, Case UI & Pipeline Orchestration):**
     - `cloud_storage.py` (provider-agnostic Google Drive / Dropbox / OneDrive / S3 / GCS URI binding, inventory ingestion with public-exposure checks, and sync plan generation)
     - `threat_intel.py` (VirusTotal v3 & VTAI MCP report normalization, non-invention / zero-detection epistemic framing, redacted URL disclosure warnings, case attachment & IOC enrichment planning)
     - `cross_source_reasoner.py` (read-only cross-source reasoning engine correlating structured cases & loose capture drops into inferred bridges, transitive clusters, unified custody timelines, and recommended next pivots)
     - `triage.py` (auto-routing + escaped dark-mode HTML/Mermaid brief)
     - `case_dashboard.py` (loopback-confined `ThreadingHTTPServer` on `127.0.0.1:8767` mounting multiple external sources simultaneously for in-place editing)
     - `osint_pipeline.py` (end-to-end `run_osint_case_pipeline` chaining triage -> pivots -> entity resolution -> independence -> ACH -> temporal diff -> bundle & exports)

## 2. Hard Epistemic & Safety Invariants

| Guardrail | Enforcement Mechanism |
|---|---|
| **Offline-First & SSRF-Safe HTTP** | Commands default to passive parsing (`source_mode: "offline_capture"`). Opt-in `--live` resolves DNS before connecting, rejects loopback/RFC1918/CGNAT/link-local/metadata IPs, strips URL credentials, and re-validates every redirect hop up to `max_redirects=5`. |
| **Sealed Provenance & 3-Valued Facets** | `source_provenance` (`offline_capture` \| `cached` \| `live`, `fetched_at_utc`, `source_url`) is hashed inside `evidence_id`. Facets never claim `absent` or certain removals under partial/truncated coverage. |
| **Source vs. Inference Boundary** | Web tech hints, GitHub commit emails, cross-artifact pivots, entity clusters, and ACH scores carry explicit `inferred: true` / `analytical_judgment: true` flags and project distinctly in Isnad ledgers and [`../records/`](../records/_index.md). |
| **Mandatory PII & Secret Redaction** | RDAP vCard emails/phones and `.eml` sender addresses redact by default (`--no-redact-pii` opt-in); HTTP secrets, bearer tokens, and raw indicators pass through `_SECRET_REDACT_RULES`; HTML briefs escape all user/target fields (`html.escape`). |
| **XXE, Zip-Slip & Bomb Defenses** | XML feeds, PDF XMP, and OOXML/ODF `docProps`/`meta.xml` reject `<!DOCTYPE`/`<!ENTITY>`; ZIP/PNG readers check traversal paths, `max_members`, and `max_decompress_bytes`. |

## 3. Cross-Harness Interchange Contracts

- **Knowledge Graph Triples (`kg-export`):** Emits `osint_core.kg_triples/1` triples with `provenance: ev:<sha256>` and `inferred` flags for `harness-knowledge-graph` and `harness-ontology-spider`.
- **GeoJSON Features (`geojson-export`):** Projects JPEG EXIF GPS coordinates into RFC 7946 `FeatureCollection` points for `harness-geospatial-gis` (`gods-eye-view`).
- **Epistemic Isnad & ICM Cards (`isnad-export` / `case-card` / `run-case`):** Generates verified vs. hypothesis claim ledgers, ACH matrices, source-independence reports, and [`_templates/record-template.md`](../_templates/record-template.md)-compatible cards for `records/` (see showcase card [case-demo-osint.md](../records/case-demo-osint.md)).
