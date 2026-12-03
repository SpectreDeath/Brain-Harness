# 03_delivery Contract — `harness-reverse-engineering`

One job: Epistemic Isnad provenance verification and ICM delivery gate audit.

## Scope
Ground Stage 01 and Stage 02 claims with verified file/SHA-256 lineage and run dock/ICM gates.
Allowed skills: `epistemic-isnad-audit`, `icm-workspace-architect`.

## Inputs
- Domain voice & boundaries: `../../_shared/voice.md`
- Stage 02 outputs: `../02_draft/output/output.md`, `../02_draft/output/rol_ledger.json`, `../02_draft/output/differential_report.json`, `../02_draft/output/release_diff.json`

## Process
1. Read `../../_shared/voice.md` and verify Stage 02 outputs exist.
2. Verify `output/isnad_proof.json` via `python ../../.agents/skills/epistemic-isnad-audit/scripts/isnad_audit.py verify output/isnad_proof.json --root ../.. --strict --json-output`.
3. Record final delivery certificate summary in `output/output.md`.
4. Run `harness dock run harness-reverse-engineering audit-docs`, `icm-audit`, `icm-links`, `icm-verdicts`, and `test`.

## Outputs
- `output/isnad_proof.json` — verified Isnad lineage payload.
- `output/output.md` — final delivery summary and gate receipts.

## Check
Verify `isnad_audit.py verify --strict` and ICM/dock gates pass; write `check.md` starting with `pass: <reason>` or `fail: <reason>`.
