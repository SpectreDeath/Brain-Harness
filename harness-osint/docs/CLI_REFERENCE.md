# CLI Reference: `harness-osint`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

All OSINT CLI tools live under `.agents/skills/agent-reach-browser-bridge/scripts/`, delegate domain logic to `_tools/osint_core/` (pure Python 3.11+ stdlib), default to passive offline inspection unless `--live` is explicitly passed (supporting `--cache-dir` / `--cache-ttl`), and emit canonical `osint_core.envelope/1` JSON or structured `TargetFailure` / `BudgetExceededError` errors.

---

## 1. Unified OSINT Triage, Pipeline, Case Bundles & Cards (`osint_triage.py`)

| Command | Arguments / Options | Behavior |
|---|---|---|
| `triage` | `TARGET` (`--html PATH`, `--detail auto\|summary\|complete`, `--budget-bytes INT`, `-o/--output`) | Auto-routes local OSINT captures or case directories (`osint_directory` + entity pivot correlation) + escaped Mermaid/GeoJSON HTML brief. |
| `run-case` | `TARGET` (`--case-id STR`, `--title STR`, `--hypotheses JSON`, `--output-dir DIR`, `--detail summary\|full`) | Runs end-to-end passive pipeline: triage -> pivots -> entity resolution -> source independence -> ACH -> bundle, card, HTML brief & KG/GeoJSON/Isnad exports. |
| `correlate` | `EVIDENCE_FILES...` (`-o/--output`) | Correlates domains, emails, handles, authors, trackers, cert SANs, and GPS areas across envelopes with explicit `inferred: true` hypotheses. |
| `corroborate` | `MANIFEST_JSON` (`--now-utc STR`, `--detail summary\|complete`, `-o/--output`) | Scores claim corroboration by independent derivation units as Subjective Logic `(b, d, u, a)` with `[b, b+u]` bounds, explicit `u_basis`, identity-vs-link separation, complete-coverage absence gating, sealed envelope (`ev:<sha256>`), `bundle/2`, and `kg_triples/1`. |
| `view` | `EVIDENCE_JSON` (`--collection STR`, `--offset INT=0`, `--limit INT=64`, `--fields CSV`, `--max-response-bytes INT`) | Deterministic offline paging/projection with byte-budget auto-shrinking over saved envelopes. |
| `bundle-pack` | `EVIDENCE_FILES...` (`--case-id STR`, `-o/--output`) | Verifies each envelope's `evidence_id` (including sealed `source_provenance`) and packs an `evidence_format: 2` case bundle (`case:<sha256>`). |
| `bundle-inspect` | `BUNDLE_JSON` (`--filter-kind`, `--filter-sha256`, `--evidence-id`, `--detail`, `--budget-bytes`) | Verifies bundle + per-entry integrity and filters entries deterministically under delivery budgets. |
| `case-card` | `EVIDENCE_JSON` (`--case-id STR`, `--title STR`, `-o/--output`) | Verifies bundle/envelope integrity and renders an ICM investigation Markdown card compatible with `records/`. |
| `kg-export` | `EVIDENCE_JSON` (`-o/--output`) | Projects an envelope or case bundle into `osint_core.kg_triples/1` triples with `provenance` and `inferred` flags. |
| `geojson-export` | `EVIDENCE_JSON` (`-o/--output`) | Exports EXIF GPS coordinates as GeoJSON `FeatureCollection` for `harness-geospatial-gis`. |
| `isnad-export` | `EVIDENCE_JSON` (`-o/--output`) | Exports `VERIFIED` primary captures vs `HYPOTHESIS [UNVERIFIED]` inferences for `epistemic-isnad-audit`. |
| `case-create` / `case-list` / `case-show` | `CASE_ID` (`--title`, `--lead`, `--tag`, `--cases-dir`) | Manages persistent hash-chained investigation case workspaces under `cases/`. |
| `case-add-evidence` / `case-note` / `case-status` | `CASE_ID` (`--file`, `--note`, `STATUS`) | Attaches hashed captures, records secret-redacted notes, and validates lifecycle state transitions. |
| `cloud-link` / `cloud-ingest` / `cloud-sync-plan` | `CASE_ID` / `URI` / `INVENTORY_JSON` | Binds Google Drive, Dropbox, OneDrive, S3, or GCS targets to cases, ingests cloud folder inventories, and prepares upload/sync plans. |
| `cloud-pull-gdrive` | `FOLDER_ID_OR_URL` (`--max`, `--case-id`, `-o`) | Invokes installed `gdrive readonly ls` plugin CLI (when authenticated) and wraps folder items into `osint_core.envelope/1`. |
| `vt-ingest` | `REPORT_JSON` (`--indicator`, `--indicator-type`, `--case-id`, `--cases-dir`, `--attach`, `--source-mode`) | Normalizes VirusTotal v3 or VTAI MCP reports into epistemic `osint_core.envelope/1` (`safety_proven: false`) and optionally attaches to a managed case. |
| `ioc-enrich` | `--target PATH` / `--indicator STR` / `--case-id STR` (`--allow-full-url`, `--cases-dir`, `-o`) | Deduplicates hashes/domains/global IPs/URLs and plans quota-aware VirusTotal MCP lookups (downgrading secret-bearing URLs to domains by default). |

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

## 4. Developer Attribution, Entity Resolution, Provenance & ACH (`osint_entities.py`)

| Command | Arguments / Options | Behavior |
|---|---|---|
| `github` | `TARGET` (`--live`, `--no-events`, `--cache-dir`, `--cache-ttl`, `--timeout`) | Inspects GitHub user profile + `PushEvent` commit author email pivots (`inferred: true`). |
| `pkg-registry` | `TARGET` (`--ecosystem pypi\|npm`, `--live`, `--cache-dir`, `--cache-ttl`, `--timeout`) | Extracts PyPI or npm author/maintainer emails, project URLs, and repo links. |
| `corp-filing` | `TARGET` (`--kind auto\|sec\|gleif`, `--live`, `--cache-dir`, `--cache-ttl`, `--timeout`) | Parses SEC EDGAR submissions, GLEIF LEI records, or OpenSanctions/FollowTheMoney entities. |
| `bridge-reach` | `REACH_JSON` (`-o/--output`) | Converts Agent-Reach Schema v1 envelopes into canonical redacted `osint_core.envelope/1`. |
| `bridge-discovery` | `DISCOVERY_JSON` (`-o/--output`) | Converts `discovery-index-scout` results into canonical `osint_core.envelope/1`. |
| `osint-diff` | `LEFT_JSON RIGHT_JSON` (`-o/--output`) | Compares two OSINT envelopes or case bundles over time while flagging partial-coverage uncertainty on removals. |
| `resolve-entities` | `INPUTS...` (`--min-confidence FLOAT`, `-o/--output`) | Transitive alias normalization (`Inc`/`LLC`/`GmbH`/`Ltd`) and registry/network clustering with `inferred: true` confidence scores. |
| `independence` | `INPUTS...` (`-o/--output`) | Measures effective independent sources vs. syndicated/circular reporting clusters across Tiers 1–3. |
| `ach` | `INPUTS...` (`--hypotheses JSON`, `-o/--output`) | Builds a weighted Analysis of Competing Hypotheses matrix highlighting disconfirming evidence IDs. |

## 5. Public Power Records & Tabular Profiling (`osint_records.py`)

| Command | Arguments / Options | Behavior |
|---|---|---|
| `usaspending` | `TARGET` (`--live`, `--cache-dir`, `--cache-ttl`, `--timeout`) | Parses USAspending federal contract/grant awards, amounts, UEIs, and awarding agencies. |
| `nonprofit990` | `TARGET` (`--live`, `--cache-dir`, `--cache-ttl`, `--timeout`) | Inspect ProPublica Nonprofit Explorer IRS Form 990 JSON. |
| `court-docket` | `TARGET` (`--live`, `--cache-dir`, `--cache-ttl`, `--timeout`) | Inspect CourtListener / RECAP federal docket JSON. |
| `lobbying` | `TARGET` (`--live`, `--cache-dir`, `--cache-ttl`, `--timeout`) | Inspect FEC campaign finance or Senate LDA lobbying JSON. |
| `tabular-ingest` | `TARGET` (`--keyword STR`, `--delimiter CHAR`, `-o/--output`) | Stream-profile a CSV, TSV, or JSONL OSINT corpus with column types, domains/emails, and keyword hits. |

## 6. Timed Transcripts & Comms Forensics (`osint_comms.py`)

| Command | Arguments / Options | Behavior |
|---|---|---|
| `transcript` | `TARGET` (`--keyword STR`, `-o/--output`) | Extracts speakers, domains, and `[t=X.Xs]` timestamp citations from YouTube JSON, WebVTT, or SRT captions. |
| `eml-headers` | `TARGET` (`--no-redact-pii`, `-o/--output`) | Parses RFC 5322 headers only (chronological `Received` hops, global hop IPs, SPF/DKIM/DMARC verdicts) without touching body HTML. |
| `pgp-key` | `TARGET` (`--redact-pii`, `-o/--output`) | Pure-stdlib RFC 4880 ASCII-armored PGP public key parser yielding SHA-1 v4 fingerprints, key IDs, and User IDs. |

## OSINT Case Manager & Interactive UI (`osint_triage.py`)

All case commands connect directly to external folders/drives (`--cases-dir` or connected `--source` IDs in `~/.harness_osint/sources.json`), edit data in place where stored, and block in-repo writes unless `--allow-in-repo` is explicitly passed. Invoke via `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py <command>`:

| Command | Arguments / Flags | Description |
|---|---|---|
| `source-add` | `ROOT_PATH` (`--id`, `--label`, `--mode read_write\|read_only`, `--kind`, `--create`) | Connect an external data folder/drive/synced-cloud directory in place (never copies files into repo). |
| `workspace-init` | `ROOT_PATH` (`--id`, `--label`, `--kind`, `--cloud-uri`, `--no-connect`) | Scaffold standard external investigation layout (`datasets/`, `scripts/`, `reports/`, `corpora/`, `artifacts/`, `cases/`, `_records/`) and connect `cases/` in place. |
| `source-list` | `--registry`, `-o` | List connected external data sources, mount health, mode, and case counts. |
| `source-remove` | `SOURCE_ID` (`--registry`, `-o`) | Detach a data source pointer from the registry without deleting files on disk. |
| `case-create` | `CASE_ID` (`--title`, `--lead`, `--tag`, `--summary`, `--source`, `--cases-dir`, `-o`) | Initialize a hash-chained case ledger in place inside an external writable source. |
| `case-list` | `--status`, `--tag`, `--source`, `--cases-dir` (repeatable), `-o` | Aggregate and list cases across all connected external data sources. |
| `case-show` | `CASE_ID` (`--source`, `--cases-dir`, `-o`) | Verify full SHA-256 custody chain and emit complete case record envelope. |
| `case-add-evidence` | `CASE_ID` (`--file`, `--ref`, `--sha256`, `--kind`, `--label`, `--source`) | Register an in-place evidence reference (`imported_into_repo: false`) without copying bytes. |
| `case-note` | `CASE_ID` `--note` (`--author`, `--hypothesis`, `--source`) | Append a redacted analyst note or ACH hypothesis link in place. |
| `case-status` | `CASE_ID` `STATUS` (`--reason`, `--source`) | Transition case lifecycle (`open` / `active` / `paused` / `closed` / `archived`) in place. |
| `case-add-entity` | `CASE_ID` `--type` `--value` (`--role`, `--confidence`, `--notes`, `--source`) | Register tracked subjects/entities (`domain`, `ip`, `email`, `handle`, `org`, `person`, `hash`, `url`, `other`). |
| `case-task` | `CASE_ID` (`--title`, `--assignee`, `--priority` \| `--task-id`, `--status`, `--outcome`, `--source`) | Add an investigative task (`T-001`, ...) or transition task status in place. |
| `case-search` | `QUERY` (`--status`, `--tag`, `--source`, `--cases-dir` repeatable, `-o`) | Full-text search across all connected external data sources without moving data. |
| `case-reason` | `[QUESTION]` (`--indicator`, `--source`, `--cases-dir` repeatable, `--no-loose-files`, `--format json\|markdown`, `-o`) | Read-only analytical synthesis across all connected sources (shared bridges, transitive clusters, unified timeline, and next leads). |
| `case-audit` | `--rebuild-index`, `--source`, `--cases-dir` repeatable, `-o` | Verify hash-chained custody integrity across connected sources and rebuild writable `index.json` files. |
| `case-export` | `CASE_ID` (`--out-dir`, `--records-dir`, `--no-sync-records`, `--source`, `-o`) | Export Markdown + HTML dossier inside the case source and sync in-source `_records/`. |
| `case-dashboard` | `--host 127.0.0.1`, `--port 8767`, `--cases-dir` (repeatable), `--registry`, `--open-browser` | Serve the loopback Multi-Source OSINT Case Manager & Custody Console web UI. |

### Declared Limitations (`corroborate`)

- Seals (`evitem:`, `ev:`, `case:`, and `compb:`) are unkeyed SHA-256 tamper-evident digests (not keyed signatures).
- Independence collapse handles declared derivation chains, shared `origin_id`, and exact `capture_sha256` matches; undeclared syndication or paraphrased rewrites remain a residual.
- Uncertainty `u` is derived explicitly via `u_basis` (no silent fixed `u=0.40`); scoring floors and threshold bounds prevent manifest weakening (`disconfirmation_weight >= 2.0`, `prior_weight_W >= 2.0`, `b_min >= 0.60`, `u_max <= 0.35`, `p_max <= 0.35`), gates evaluate `[b, b+u]` bounds and enforce `b <= d` tie = no-pass (`UNCERTAIN`), and any unknown key blocks decisive gate verdicts (`ALLOW`/`REFUSE`) to `UNCERTAIN`/`UNKNOWN`.
- Identity and link claims are scored separately; `name_match` items stay `candidate_only` (`establishes_identity: false`).
- Absence of evidence or contradictions is claimable only when coverage declares `status="complete"`, `truncated=false`, `omitted_count=0`, `search_space_complete=true`, zero unknown keys, and zero epistemic penalties.
- Embedded exec/prompt-override strings are flagged via static regexes and never executed; novel obfuscated payloads remain a residual.
