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

## Scenario 3: Multi-Source In-Place Investigation Lifecycle & Case Dashboard

- **Trigger / Input:** Connect multiple external folders/drives/synced-cloud directories simultaneously (`source-add`, repeatable `--cases-dir`, or browser Sources panel) without importing files into the git repository, and edit cases in place where they live.
- **Command / Stage Sequence:**
  Connect external sources (`source-add D:\Cases\ClientA --mode read_write`, `source-add E:\Archive\OldCases --mode read_only`), manage entities/tasks/notes/evidence/exports in place (`case-create`, `case-add-entity`, `case-task`, `case-search`, `case-reason "How are ClientA and OldCases linked?"`, `case-audit`, `case-export`), or launch `osint_triage.py case-dashboard --port 8767`.
- **Expected Artifact:** Verified `<EXTERNAL_SOURCE>/<CASE_ID>/case.json` custody ledgers edited in place, in-source `exports/` + `_records/`, and external pointer registry `~/.harness_osint/sources.json` (zero data written inside git).
- **Pass/Fail Check:** In-repo paths are refused unless `--allow-in-repo` is passed; `read_only` mounts block mutations; `case-audit` reports `all_valid: true` across connected sources.

## Scenario 4: Cold-Agent & Drift Verification

- **Trigger / Input:** Cold agent or scheduled governance audit on the materialized directory.
- **Command / Stage Sequence:** Read [../AGENTS.md](../AGENTS.md) and [../CONTEXT.md](../CONTEXT.md), then run `harness dock run harness-osint validate`, `harness dock run harness-osint audit-docs`, `harness dock run harness-osint test`, and `harness spawn check-drift .`.
- **Expected Artifact:** `DOCK_HARNESS_OK`, `DOCS_AUDIT_OK`, passing pytest suite, and JSON drift report with `drifted: false`.
- **Pass/Fail Check:** Exit code 0 across all validation commands.
