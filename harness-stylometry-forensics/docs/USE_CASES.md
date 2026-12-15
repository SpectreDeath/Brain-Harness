# Worked Use Cases: `harness-stylometry-forensics`

Links: [README](../README.md) | [Operational Contract](../CONTEXT.md) | [Runbook](RUNBOOK.md)

## Scenario 1: Authorship Attribution & Rolling Delta Verification

- **Trigger / Input:** Unknown suspect manuscript (`fixtures/sample_suspect.txt`), candidate author corpora (`fixtures/candidates.json`), and impostor pool (`fixtures/impostors.json`).
- **Command / Stage Sequence:** Run `fingerprint`, `compare-authors`, `rolling-delta`, and `verify-impostors` via `stylo_cli.py`.
- **Expected Artifact:** Sealed `stylo_core.envelope/1` records and `stylo_core.bundle/2` ranking `author_mercer` above `author_vance` with explicit confidence margin.
- **Pass/Fail Check:** `python -m pytest -q tests` and `python _tools/audit_docs.py` pass with zero errors.

## Scenario 2: Watermark, Veracity & Contradiction Screening

- **Trigger / Input:** Suspicious prose with invisible Unicode markers and conflicting claims (`fixtures/sample_watermarked.txt`).
- **Command / Stage Sequence:** Run `scan-watermarks`, `audit-veracity`, and `audit-rhetoric`, then `kg-export` for `harness-knowledge-graph`.
- **Expected Artifact:** `U+200B` invisible marker offsets, NTS trust classification, and pairwise claim contradiction evidence sealed into `stylo_core.kg_triples/1`.
- **Pass/Fail Check:** All envelopes verify cleanly via `inspect-bundle` and pass `_compose` schema validation.
