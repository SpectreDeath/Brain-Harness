# Architecture & Invariants: `harness-osint`

Links: [README](../README.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

## 1. Deep-Module Layered Topology

`harness-osint` separates **ICM case governance & Brain skills** from **pure-stdlib OSINT parsing and collection** through `_tools/osint_core/`:

1. **Skill CLI Adapters (`.agents/skills/agent-reach-browser-bridge/scripts/`)** — Thin `click` wrappers handling flags, UTF-8 Windows console streams (`configure_utf8_streams`), `@guarded` structured JSON error emission, and delivery byte-budgeting.
2. **Core OSINT Seam (`_tools/osint_core/`)** — Pure Python 3.11+ standard library modules with **zero `harness.*` imports** and **zero third-party runtime dependencies**, allowing offline forensics and opt-in public HTTPS queries cleanly standalone or through `dock.yaml`:
   - **Foundation:** `io_guard.py`, `envelope.py`
   - **Domain Adapters:** `infra_recon.py` (RDAP, DoH DNS, CT logs, web surface), `archive_media.py` (Wayback CDX, GDELT/RSS/Atom, JPEG EXIF/GPS, PNG chunks, PDF Info/XMP)
   - **Correlation & Interchange:** `entity_pivots.py`, `case_bundle.py`, `triage.py`

## 2. Hard Epistemic & Safety Invariants

| Guardrail | Enforcement Mechanism |
|---|---|
| **Offline-First & Public-Only** | Every command defaults to passive parsing of local captures (`source_mode: "offline_capture"`). Network fetches require explicit `--live` and only allow public `http://`/`https://` endpoints under `timeout_seconds` & `max_fetch_bytes`. |
| **3-Valued Facet Semantics** | Separates `available`, `absent`, and `unknown`; never claims absence when truncated or unqueried (e.g., DNS without TXT marks `email_auth_posture` as `unknown`). |
| **Source vs. Inference Boundary** | Tech fingerprints (`web_surface`) and cross-artifact entity pivots (`correlate_entity_pivots`) carry `"inferred": true` and map to `HYPOTHESIS [UNVERIFIED]` in `export_isnad_claims`. |
| **Mandatory PII & Secret Redaction** | RDAP vCard emails/phones redact by default (`--no-redact-pii` opt-in); HTTP headers (`Authorization`, `Cookie`, `Set-Cookie`, `X-API-Key`) and raw indicator streams pass through `_SECRET_REDACT_RULES`. |
| **XXE & Zip-Bomb Defenses** | XML news feeds reject `<!DOCTYPE`/`<!ENTITY>`; PNG `zTXt` decompression enforces `max_decompress_bytes`. |

## 3. Cross-Harness Interchange Contracts

- **Knowledge Graph Triples (`kg-export`):** Emits `osint_core.kg_triples/1` triples with `provenance: ev:<sha256>` and `inferred` flags for `harness-knowledge-graph` and `harness-ontology-spider`.
- **GeoJSON Features (`geojson-export`):** Projects JPEG EXIF GPS coordinates into RFC 7946 `FeatureCollection` points for `harness-geospatial-gis` (`gods-eye-view`).
- **Epistemic Isnad Ledger (`isnad-export`):** Generates `VERIFIED` vs `HYPOTHESIS [UNVERIFIED]` claim tables compatible with `epistemic-isnad-audit`.
