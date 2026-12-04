# Architecture & Invariants: `harness-osint`

Links: [README](../README.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

## 1. Deep-Module Layered Topology

`harness-osint` separates **ICM case governance & Brain skills** from **pure-stdlib OSINT parsing and collection** through `_tools/osint_core/`:

1. **Skill CLI Adapters (`.agents/skills/agent-reach-browser-bridge/scripts/`)** — Thin `click` wrappers (`osint_triage.py`, `osint_infra.py`, `osint_media_archive.py`, `osint_entities.py`) handling flags, UTF-8 Windows console streams (`configure_utf8_streams`), `@guarded` structured JSON error emission, and delivery byte-budgeting.
2. **Core OSINT Seam (`_tools/osint_core/`)** — Pure Python 3.11+ standard library modules with **zero `harness.*` imports** and **zero third-party runtime dependencies**, organized cleanly by acyclic layer rank:
   - **Layer 0 (Foundation):** `io_guard.py` (SSRF/DNS/redirect validation, disk HTTP cache, redaction), `envelope.py` (sealed `source_provenance`, `evidence_id`)
   - **Layer 1 (Domain Adapters):** `infra_recon.py` (RDAP, DoH DNS/SPF/CAA/BIMI, CT logs, web trackers), `infra_tls_asn.py` (RIPEstat ASN/BGP/PTR, pure-stdlib X.509 DER/PEM/TLS parser), `archive_media.py` (Wayback CDX, GDELT/RSS/Atom, JPEG EXIF/GPS/XMP, PNG chunks, PDF UTF-16BE/XMP, OOXML/ODF metadata), `dev_attrib.py` (GitHub, PyPI, npm), `public_records.py` (SEC EDGAR, GLEIF LEI, OpenSanctions/FollowTheMoney)
   - **Layer 2 (Correlation):** `entity_pivots.py` (12-platform handle extraction, public vs. non-public IPv4 split, `inferred: true` cross-envelope pivots)
   - **Layer 3–4 (Interchange & Triage):** `osint_bridges.py` (`ReachEnvelope` v1 & `discovery-index-scout` adapters, `diff_osint_snapshots`), `case_bundle.py` (`evidence_format: 2` bundles, `view` paging, `render_case_record_markdown`, KG/GeoJSON/Isnad exports), `triage.py` (auto-routing + escaped dark-mode HTML/Mermaid brief)

## 2. Hard Epistemic & Safety Invariants

| Guardrail | Enforcement Mechanism |
|---|---|
| **Offline-First & SSRF-Safe HTTP** | Commands default to passive parsing (`source_mode: "offline_capture"`). Opt-in `--live` resolves DNS before connecting, rejects loopback/RFC1918/CGNAT/link-local/metadata IPs, strips URL credentials, and re-validates every redirect hop up to `max_redirects=5`. |
| **Sealed Provenance & 3-Valued Facets** | `source_provenance` (`offline_capture` \| `cached` \| `live`, `fetched_at_utc`, `source_url`) is hashed inside `evidence_id`. Facets never claim `absent` or certain removals under partial/truncated coverage. |
| **Source vs. Inference Boundary** | Web tech hints, GitHub commit emails, and cross-artifact pivots carry `"inferred": true` and project as `HYPOTHESIS [UNVERIFIED]` in Isnad claims and investigation cards. |
| **Mandatory PII & Secret Redaction** | RDAP vCard emails/phones redact by default (`--no-redact-pii` opt-in); HTTP secrets and raw indicator streams pass through `_SECRET_REDACT_RULES`; HTML briefs escape all user/target fields (`html.escape`). |
| **XXE, Zip-Slip & Bomb Defenses** | XML feeds, PDF XMP, and OOXML/ODF `docProps`/`meta.xml` reject `<!DOCTYPE`/`<!ENTITY>`; ZIP/PNG readers check traversal paths, `max_members`, and `max_decompress_bytes`. |

## 3. Cross-Harness Interchange Contracts

- **Knowledge Graph Triples (`kg-export`):** Emits `osint_core.kg_triples/1` triples with `provenance: ev:<sha256>` and `inferred` flags for `harness-knowledge-graph` and `harness-ontology-spider`.
- **GeoJSON Features (`geojson-export`):** Projects JPEG EXIF GPS coordinates into RFC 7946 `FeatureCollection` points for `harness-geospatial-gis` (`gods-eye-view`).
- **Epistemic Isnad & ICM Cards (`isnad-export` / `case-card`):** Generates verified vs. hypothesis claim ledgers and [`_templates/record-template.md`](../_templates/record-template.md)-compatible cards for `records/`.
