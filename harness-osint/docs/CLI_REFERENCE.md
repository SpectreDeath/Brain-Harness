# CLI Reference: `harness-osint`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

All OSINT CLI tools live under `.agents/skills/agent-reach-browser-bridge/scripts/`, delegate domain logic to `_tools/osint_core/` (pure Python 3.11+ stdlib), default to passive offline inspection unless `--live` is explicitly passed (supporting `--cache-dir` / `--cache-ttl`), and emit canonical `osint_core.envelope/1` JSON or structured `TargetFailure` / `BudgetExceededError` errors.

---

## 1. Unified OSINT Triage, Case Bundles & Cards (`osint_triage.py`)

| Command | Arguments / Options | Behavior |
|---|---|---|
| `triage` | `TARGET` (`--html PATH`, `--detail auto\|summary\|complete`, `--budget-bytes INT`, `-o/--output`) | Auto-routes local OSINT captures or case directories (`osint_directory` + entity pivot correlation) + escaped Mermaid/GeoJSON HTML brief. |
| `correlate` | `EVIDENCE_FILES...` (`-o/--output`) | Correlates domains, emails, handles, authors, trackers, cert SANs, and GPS areas across envelopes with explicit `inferred: true` hypotheses. |
| `view` | `EVIDENCE_JSON` (`--collection STR`, `--offset INT=0`, `--limit INT=64`, `--fields CSV`, `--max-response-bytes INT`) | Deterministic offline paging/projection with byte-budget auto-shrinking over saved envelopes. |
| `bundle-pack` | `EVIDENCE_FILES...` (`--case-id STR`, `-o/--output`) | Verifies each envelope's `evidence_id` (including sealed `source_provenance`) and packs an `evidence_format: 2` case bundle (`case:<sha256>`). |
| `bundle-inspect` | `BUNDLE_JSON` (`--filter-kind`, `--filter-sha256`, `--evidence-id`, `--detail`, `--budget-bytes`) | Verifies bundle + per-entry integrity and filters entries deterministically under delivery budgets. |
| `case-card` | `EVIDENCE_JSON` (`--case-id STR`, `--title STR`, `-o/--output`) | Verifies bundle/envelope integrity and renders an ICM investigation Markdown card compatible with `records/`. |
| `kg-export` | `EVIDENCE_JSON` (`-o/--output`) | Projects an envelope or case bundle into `osint_core.kg_triples/1` triples with `provenance` and `inferred` flags. |
| `geojson-export` | `EVIDENCE_JSON` (`-o/--output`) | Exports EXIF GPS coordinates as GeoJSON `FeatureCollection` for `harness-geospatial-gis`. |
| `isnad-export` | `EVIDENCE_JSON` (`-o/--output`) | Exports `VERIFIED` primary captures vs `HYPOTHESIS [UNVERIFIED]` inferences for `epistemic-isnad-audit`. |

## 2. Infrastructure Reconnaissance (`osint_infra.py`)

| Command | Arguments / Options | Behavior |
|---|---|---|
| `rdap` | `TARGET` (`--live`, `--no-redact-pii`, `--cache-dir`, `--cache-ttl`, `--timeout`) | Parses offline RDAP JSON or queries `rdap.org` (domain/IP), statuses, nameservers, DNSSEC, and vCards. |
| `dns` | `TARGET` (`--live`, `--provider cloudflare\|google`, `--record-type`, `--cache-dir`, `--cache-ttl`) | Parses DoH JSON answers (or queries DoH live), extracts CAA/BIMI, and evaluates SPF directives & DMARC posture. |
| `ct-logs` | `TARGET` (`--live`, `--cache-dir`, `--cache-ttl`, `--timeout`) | Parses `crt.sh` Certificate Transparency JSON (or queries live) for unique hostnames and issuers. |
| `web-surface` | `TARGET` (`--live`, `--cache-dir`, `--cache-ttl`, `--timeout`) | Extracts scrubbed HTTP headers, `robots.txt`, `security.txt`, `<meta>`, GA/GTM/AdSense/FB tracker IDs, favicons, and `inferred` tech hints. |
| `asn` | `TARGET` (`--live`, `--cache-dir`, `--cache-ttl`, `--timeout`) | Inspects ASN/BGP prefix ownership & reverse PTR records from offline JSON or RIPEstat. |
| `tls-cert` | `TARGET` (`--port INT=443`, `--live`, `--timeout`) | Parses offline PEM/DER X.509 certificates or performs a passive SSRF-validated TLS handshake to inspect SANs, issuer, subject & SHA-256. |

## 3. Archives, Feeds, Media & Document Metadata (`osint_media_archive.py`)

| Command | Arguments / Options | Behavior |
|---|---|---|
| `wayback` | `TARGET` (`--live`, `--limit`, `--cache-dir`, `--cache-ttl`, `--timeout`) | Parses Wayback CDX JSON/TSV snapshot timelines and unique content digests. |
| `news-feed` | `TARGET` (`--live`, `--cache-dir`, `--cache-ttl`, `--timeout`) | Parses GDELT DOC 2.0 JSON, JSON Feed, or XXE-safe RSS/Atom XML into normalized article mentions. |
| `metadata` | `TARGET` (`-o/--output`) | Pure-stdlib offline EXIF/GPS/timezone/XMP (JPEG), PNG `tEXt`/`zTXt`/`iTXt`, PDF UTF-16BE/XMP/`suspicious_actions`, and OOXML/ODF inspection. |
| `indicators` | `TARGET` (`-o/--output`) | Extracts redacted URLs, domains, emails, 12-platform social handles, public vs. non-public IPv4, `.onion`, ETH, and contextual PGP fingerprints. |

## 4. Developer Attribution, Public Records, Bridges & Diff (`osint_entities.py`)

| Command | Arguments / Options | Behavior |
|---|---|---|
| `github` | `TARGET` (`--live`, `--no-events`, `--cache-dir`, `--cache-ttl`, `--timeout`) | Inspects GitHub user profile + `PushEvent` commit author email pivots (`inferred: true`). |
| `pkg-registry` | `TARGET` (`--ecosystem pypi\|npm`, `--live`, `--cache-dir`, `--cache-ttl`, `--timeout`) | Extracts PyPI or npm author/maintainer emails, project URLs, and repo links. |
| `corp-filing` | `TARGET` (`--kind auto\|sec\|gleif`, `--live`, `--cache-dir`, `--cache-ttl`, `--timeout`) | Parses SEC EDGAR submissions, GLEIF LEI records, or OpenSanctions/FollowTheMoney entities. |
| `bridge-reach` | `REACH_JSON` (`-o/--output`) | Converts Agent-Reach Schema v1 envelopes into canonical redacted `osint_core.envelope/1`. |
| `bridge-discovery` | `DISCOVERY_JSON` (`-o/--output`) | Converts `discovery-index-scout` results into canonical `osint_core.envelope/1`. |
| `osint-diff` | `LEFT_JSON RIGHT_JSON` (`-o/--output`) | Compares two OSINT envelopes or case bundles over time while flagging partial-coverage uncertainty on removals. |
