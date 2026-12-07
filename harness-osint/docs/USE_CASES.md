# Worked Use Cases: `harness-osint`

Links: [README](../README.md) | [Operational Contract](../CONTEXT.md) | [Runbook](RUNBOOK.md)

## Scenario 1: Infrastructure, Public Power & Tabular Attribution

- **Trigger / Input:** Audit public infrastructure (RDAP/DoH DNS/crt.sh CT logs/ASN), federal awards/IRS 990/court/lobbying records, streaming CSV/JSONL dumps, and offline media EXIF/XMP/PDF metadata into tamper-evident `ev:<sha256>` and `evidence_format=2` case bundles.
- **Command / Stage Sequence:** Inspect [../CONTEXT.md](../CONTEXT.md), run `osint_infra.py`, `osint_records.py`, and `osint_media_archive.py`, or run `harness dock run harness-osint triage-fixtures` against [../fixtures/case_manifest.json](../fixtures/case_manifest.json).
- **Expected Artifact:** Verified `osint_core.envelope/1` JSON or `case_card.md` matching ICM shelf schema (see [../records/case-demo-osint.md](../records/case-demo-osint.md)).
- **Pass/Fail Check:** `harness icm audit .`, `harness icm links .`, `harness dock run harness-osint triage-fixtures`, and `harness dock run harness-osint audit-docs` pass with zero errors.

## Scenario 2: End-to-End Multi-Source Case Pipeline (`run-case` + ACH + Independence)

- **Trigger / Input:** Cross-reference SEC filings, federal contracts, syndicated RSS feeds, hearing transcripts, and RFC 5322 email headers while resolving entity aliases (`Inc.`/`LLC`), detecting circular wire reporting, and scoring competing hypotheses (`ACH`).
- **Command / Stage Sequence:**
  `python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py run-case fixtures/case_manifest.json --output-dir artifacts/demo_case`
- **Expected Artifact:** Tamper-evident `case_bundle.json`, ICM card `case_card.md`, escaped dark-mode `osint_brief.html`, plus `kg_triples.json`, `geospatial.geojson`, and `isnad_claims.json`.
- **Pass/Fail Check:** `entity_clusters`, `source_independence` (`effective_independent_sources < raw_capture_count` on syndicated feeds), and `ach_matrix` rank hypotheses with explicit `disconfirming_evidence_ids`.

## Scenario 3: Managed OSINT Investigation Lifecycle & Case Dashboard

- **Trigger / Input:** Manage ongoing multi-analyst cases with tracked subjects/entities, prioritized task checklists, hash-chained evidence & redacted notes, cloud vault URIs, VirusTotal enrichment plans, and ICM dossier exports.
- **Command / Stage Sequence:**
  Run `case-create`, `case-add-entity`, `case-task`, `case-note`, `case-add-evidence`, `case-search`, `case-audit --rebuild-index`, and `case-export`, or launch `osint_triage.py case-dashboard --port 8767` for the browser console.
- **Expected Artifact:** Verified `cases/<CASE_ID>/case.json` custody ledger, `<CASE_ID>_dossier.{md,html}`, and synced `records/case-<slug>.md`.
- **Pass/Fail Check:** `case-audit` reports `all_valid: true` (`invalid_count: 0`), and tampered records fail cleanly with `integrity_mismatch`.

## Scenario 4: Cold-Agent & Drift Verification

- **Trigger / Input:** Cold agent or scheduled governance audit on the materialized directory.
- **Command / Stage Sequence:** Read [../AGENTS.md](../AGENTS.md) and [../CONTEXT.md](../CONTEXT.md), then run `harness dock run harness-osint validate`, `harness dock run harness-osint audit-docs`, `harness dock run harness-osint test`, and `harness spawn check-drift .`.
- **Expected Artifact:** `DOCK_HARNESS_OK`, `DOCS_AUDIT_OK`, passing pytest suite, and JSON drift report with `drifted: false`.
- **Pass/Fail Check:** Exit code 0 across all validation commands.
