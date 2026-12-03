# 01_research Contract — `harness-reverse-engineering`

One job: Passive artifact identification, binary forensics, and signature extraction.

## Scope
Dissect binaries, bundles, and static release trees passively via REA and `_tools/re_core` without target execution.
Allowed skills: `rea-reverse-engineering`.

## Inputs
- Domain voice & boundaries: `../../_shared/voice.md`
- Static fixtures: `../../fixtures/sample_minimal.wasm`, `../../fixtures/sample_minimal.elf`, `../../fixtures/sample_capture.har`

## Process
1. Read `../../_shared/voice.md` and verify stage fixtures exist.
2. Run passive REA inspection and static ELF hardening/metadata forensics:
   - `python ../../.agents/skills/rea-reverse-engineering/scripts/rea_toolkit_engine.py inspect ../../fixtures/sample_minimal.wasm --sanitize-paths --output output/rea_inspect.json`
   - `python ../../.agents/skills/rea-reverse-engineering/scripts/binary_forensics.py inspect ../../fixtures/sample_minimal.elf --output output/elf_forensics.json`
3. Summarize SHA-256 identities, hardening, facet availability, and signatures in `output/output.md`.

## Outputs
- `output/rea_inspect.json`, `output/elf_forensics.json` — sanitized `DissectionEnvelope` JSONs.
- `output/output.md` — structured findings and deterministic metrics.

## Check
Verify `output/rea_inspect.json` and `output/elf_forensics.json` contain zero machine-local paths and `output/output.md` is non-empty; write `check.md` starting with `pass: <reason>` or `fail: <reason>`.
