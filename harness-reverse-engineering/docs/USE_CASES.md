# Worked Use Cases: `harness-reverse-engineering`

Links: [README](../README.md) | [Operational Contract](../CONTEXT.md) | [CLI Reference](CLI_REFERENCE.md) | [Architecture](ARCHITECTURE.md) | [Runbook](RUNBOOK.md)

## Scenario 1: Passive Binary Dissection & Static Forensics

- **Trigger / Input:** Passively inspect [sample_minimal.wasm](../fixtures/sample_minimal.wasm) and [sample_minimal.elf](../fixtures/sample_minimal.elf) without executing target code.
- **Command / Stage Sequence:** Follow [Stage 01 Research](../stages/01_research/CONTEXT.md):
  ```powershell
  python .agents/skills/rea-reverse-engineering/scripts/rea_toolkit_engine.py inspect fixtures/sample_minimal.wasm --sanitize-paths --output stages/01_research/output/rea_inspect.json
  python .agents/skills/rea-reverse-engineering/scripts/binary_forensics.py inspect fixtures/sample_minimal.elf --output stages/01_research/output/elf_forensics.json
  python .agents/skills/rea-reverse-engineering/scripts/binary_forensics.py sbom fixtures/sample_minimal.elf --format cyclonedx
  ```
- **Expected Artifact:** Sanitized [rea_inspect.json](../stages/01_research/output/rea_inspect.json), [elf_forensics.json](../stages/01_research/output/elf_forensics.json) (`pie`, `nx`, `relro=full`, `build_id`), and [Stage 01 output](../stages/01_research/output/output.md).
- **Pass/Fail Check:** Zero machine-local paths (`C:\`, `D:\`) and `stages/01_research/check.md` starts with `pass:`.

## Scenario 2: ROL v2 Closure, Release-Tree Diff & Isnad Proof

- **Trigger / Input:** Ingest Stage 01 envelopes into ROL, verify live owner hash against [reconstructed_add.py](../fixtures/reconstructed_add.py), compare [dossier_ghidra.json](../fixtures/dossier_ghidra.json) vs [dossier_rizin.json](../fixtures/dossier_rizin.json), diff [release_v1](../fixtures/release_v1/manifest.json) vs [release_v2](../fixtures/release_v2/manifest.json), and verify Isnad lineage.
- **Command / Stage Sequence:** Follow [Stage 02 Draft](../stages/02_draft/CONTEXT.md) and [Stage 03 Delivery](../stages/03_delivery/CONTEXT.md):
  ```powershell
  python .agents/skills/reconstruction-obligation-ledger/scripts/rol_engine.py verify stages/02_draft/output/rol_ledger.json --check-owners --root . --strict --json-output
  python .agents/skills/differential-facet-verifier/scripts/facet_engine.py verify stages/02_draft/output/differential_report.json --json-output
  python .agents/skills/rea-reverse-engineering/scripts/package_release_audit.py diff-dirs fixtures/release_v1 fixtures/release_v2 --output stages/02_draft/output/release_diff.json
  python .agents/skills/differential-facet-verifier/scripts/facet_engine.py verify stages/02_draft/output/release_diff.json --json-output
  python .agents/skills/rea-reverse-engineering/scripts/package_release_audit.py audit-exposure fixtures/release_v2
  python .agents/skills/epistemic-isnad-audit/scripts/isnad_audit.py verify stages/03_delivery/output/isnad_proof.json --root . --strict --json-output
  ```
- **Expected Artifact:** Sealed [rol_ledger.json](../stages/02_draft/output/rol_ledger.json), [differential_report.json](../stages/02_draft/output/differential_report.json), [release_diff.json](../stages/02_draft/output/release_diff.json), and [isnad_proof.json](../stages/03_delivery/output/isnad_proof.json).
- **Pass/Fail Check:** All CLI verifiers and `harness dock run harness-reverse-engineering icm-verdicts` exit `0`.

## Scenario 3: Firmware, Debug, Models, Bundles, CAPA/Deobf & Unified Triage

- **Trigger / Input:** Single-command auto-routing triage (`re_triage.py`), model/pickle/bundle auditing (`bundle_model_audit.py`), or CAPA/deobfuscation/structural-diff (`deobf_capa_audit.py`) alongside firmware & forensic log readers.
- **Command / Stage Sequence:**
  ```powershell
  python .agents/skills/rea-reverse-engineering/scripts/re_triage.py triage fixtures/sample_minimal.elf --html stages/01_research/output/triage_brief.html
  python .agents/skills/rea-reverse-engineering/scripts/bundle_model_audit.py model model.gguf --hash header
  python .agents/skills/rea-reverse-engineering/scripts/bundle_model_audit.py pickle-audit checkpoint.pt
  python .agents/skills/rea-reverse-engineering/scripts/deobf_capa_audit.py capabilities fixtures/sample_minimal.elf
  python .agents/skills/rea-reverse-engineering/scripts/deobf_capa_audit.py struct-diff fixtures/sample_minimal.elf fixtures/sample_minimal.wasm --html stages/01_research/output/struct_diff.html
  python .agents/skills/rea-reverse-engineering/scripts/re_triage.py sarif-export stages/01_research/output/elf_forensics.json
  ```
- **Expected Artifact:** Canonical `re_core.envelope/1` JSON output compatible with `rol_engine.py ingest` and `facet_engine.py compare`, plus optional XSS-safe dark-mode HTML brief.
- **Pass/Fail Check:** Secrets and keybags/IM4R values redacted, SQLite opened strictly `?mode=ro&immutable=1`, and missing optional providers (`yara`) reported with explicit unavailable reason.

## Scenario 4: Cold-Agent & Drift Verification

- **Trigger / Input:** Cold agent or scheduled governance audit on the materialized directory.
- **Command / Stage Sequence:** Read [../AGENTS.md](../AGENTS.md) and [../CONTEXT.md](../CONTEXT.md), then run `harness dock run harness-reverse-engineering validate`, `harness dock run harness-reverse-engineering audit-docs`, `harness dock run harness-reverse-engineering test`, and `harness spawn check-drift .`.
- **Expected Artifact:** `DOCK_HARNESS_OK`, `DOCS_AUDIT_OK`, passing pytest suite, and JSON drift report with `drifted: false`.
- **Pass/Fail Check:** Exit code 0 across all validation commands.
