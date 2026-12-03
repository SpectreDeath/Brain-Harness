# 02_draft Contract — `harness-reverse-engineering`

One job: ROL v2 obligation closure, release-tree digest diff, and differential facet verification.

## Scope
Ingest Stage 01 envelopes into ROL, verify live owner hashes (`--check-owners`), diff release trees, and enforce absence claimability.
Allowed skills: `reconstruction-obligation-ledger`, `differential-facet-verifier`, `rea-reverse-engineering`.

## Inputs
- Domain voice & boundaries: `../../_shared/voice.md`
- Upstream outputs: `../01_research/output/output.md`, `../01_research/output/rea_inspect.json`, `../01_research/output/elf_forensics.json`
- Multi-provider dossiers & release trees: `../../fixtures/dossier_ghidra.json`, `../../fixtures/dossier_rizin.json`, `../../fixtures/release_v1/manifest.json`, `../../fixtures/release_v2/manifest.json`, `../../fixtures/reconstructed_add.py`

## Process
1. Read `../../_shared/voice.md` and verify upstream Stage 01 outputs exist.
2. Ingest `../01_research/output/rea_inspect.json` and `../01_research/output/elf_forensics.json` via `rol_engine.py ingest`, close `ob_wasm_0001` (`reconstructed_add.py`), and run `rol_engine.py verify output/rol_ledger.json --check-owners --root ../.. --strict`.
3. Run `facet_engine.py compare` on Ghidra vs Rizin dossiers (`output/differential_report.json`) and `package_release_audit.py diff-dirs` on `release_v1` vs `release_v2` (`output/release_diff.json`), verifying both via `facet_engine.py verify`.
4. Run `facet_engine.py claim-absence` on `output/cov_complete.json` and `output/cov_truncated.json`, then write `output/output.md`.

## Outputs
- `output/rol_ledger.json`, `output/differential_report.json`, `output/release_diff.json`, `output/cov_complete.json`, `output/cov_truncated.json`, `output/output.md`.

## Check
Verify `rol_engine.py verify --check-owners --strict` and `facet_engine.py verify` pass; write `check.md` starting with `pass: <reason>` or `fail: <reason>`.
