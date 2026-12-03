# CLI Reference: `harness-osint`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

All OSINT CLI tools live under `.agents/skills/agent-reach-browser-bridge/scripts/`, delegate domain logic to `_tools/osint_core/` (pure Python 3.11+ stdlib), default to passive offline inspection unless `--live` is explicitly passed, and emit canonical `osint_core.envelope/1` JSON or structured `TargetFailure` / `BudgetExceededError` errors.

---

## 1. Unified OSINT Triage, Case Bundles & Exports (`osint_triage.py`)

| Command | Arguments / Options | Behavior |
|---|---|---|
| `triage` | `TARGET` (`--html PATH`, `--detail auto\|summary\|complete`, `--budget-bytes INT`, `-o/--output`) | Auto-routes local OSINT captures or case directories (`osint_directory` + entity pivot correlation) + optional XSS-safe HTML brief. |
| `correlate` | `EVIDENCE_FILES...` (`-o/--output`) | Correlates domains, emails, handles, authors, and GPS areas across envelopes with explicit `inferred: true` hypotheses. |
| `bundle-pack` | `EVIDENCE_FILES...` (`--case-id STR`, `-o/--output`) | Verifies each envelope's `evidence_id` and seals a tamper-evident `evidence_format: 2` case bundle (`case:<sha256>`). |
| `bundle-inspect` | `BUNDLE_JSON` (`--filter-kind`, `--filter-sha256`, `--evidence-id`, `--detail`, `--budget-bytes`) | Verifies bundle + per-entry integrity and filters entries deterministically under delivery budgets. |
| `kg-export` | `EVIDENCE_JSON` (`-o/--output`) | Projects an envelope or case bundle into `osint_core.kg_triples/1` triples with `provenance` and `inferred` flags. |
| `geojson-export` | `EVIDENCE_JSON` (`-o/--output`) | Exports EXIF GPS coordinates as GeoJSON `FeatureCollection` for `harness-geospatial-gis`. |
| `isnad-export` | `EVIDENCE_JSON` (`-o/--output`) | Exports `VERIFIED` primary captures vs `HYPOTHESIS [UNVERIFIED]` inferences for `epistemic-isnad-audit`. |

## 2. Infrastructure Reconnaissance (`osint_infra.py`)

| Command | Arguments / Options | Behavior |
|---|---|---|
| `rdap` | `TARGET` (`--live`, `--no-redact-pii`, `--timeout`) | Parses offline RDAP JSON or queries `rdap.org` (domain/IP), statuses, nameservers, DNSSEC, and vCards. |
| `dns` | `TARGET` (`--live`, `--provider cloudflare\|google`, `--record-type`) | Parses DoH JSON answers (or queries DoH live) and evaluates SPF/DMARC posture under complete TXT coverage. |
| `ct-logs` | `TARGET` (`--live`, `--timeout`) | Parses `crt.sh` Certificate Transparency JSON (or queries live) for unique hostnames and issuers. |
| `web-surface` | `TARGET` (`--live`, `--timeout`) | Extracts scrubbed HTTP headers, `robots.txt`, `security.txt`, HTML `<meta>` tags, external hosts, and `inferred` tech hints. |

## 3. Archives, Feeds, Media Metadata & Indicators (`osint_media_archive.py`)

| Command | Arguments / Options | Behavior |
|---|---|---|
| `wayback` | `TARGET` (`--live`, `--limit`, `--timeout`) | Parses Wayback CDX JSON/TSV snapshot timelines and unique content digests. |
| `news-feed` | `TARGET` (`--live`, `--timeout`) | Parses GDELT DOC 2.0 JSON, JSON Feed, or XXE-safe RSS/Atom XML into normalized article mentions. |
| `metadata` | `TARGET` (`-o/--output`) | Pure-stdlib offline EXIF/GPS/XMP (JPEG), PNG `tEXt`/`zTXt`/`iTXt`, and PDF Info/XMP/`suspicious_actions` inspection. |
| `indicators` | `TARGET` (`-o/--output`) | Extracts redacted URLs, domains, emails, social handles, IPv4, Tor `.onion`, ETH addresses, and PGP fingerprints. |
