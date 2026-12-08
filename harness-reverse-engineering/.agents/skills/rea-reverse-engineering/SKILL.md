---
name: rea-reverse-engineering
description: Dissect, route, and extract semantic signatures from native binaries, PE/.NET assemblies, Android APKs, JS bundles, WASM, EVM bytecode, and firmware using the unified REA toolkit. Do not use for live exploit execution, active network scanning, or generic source-code linting.
---

# REA Reverse-Engineering Toolkit

The **rea-reverse-engineering** skill provides a unified architectural gateway for software reverse engineering, binary layout inspection, decompiler orchestration, and semantic signature extraction across 14 artifact categories. It enforces strict 3-valued facet availability semantics and bridges observations directly into the Reconstruction Obligation Ledger and Knowledge Vault.

See [CARD.md](CARD.md) for the companion summary card, operational stages, and mandatory invariants checklist.
Consult [references/routing-matrix.md](references/routing-matrix.md) for the deterministic artifact-type routing rules and [references/facet-semantics.md](references/facet-semantics.md) for the 3-valued availability and absence claimability gates.

---

## 1. Trigger Bounds & Deflection

### Activation Triggers
- Reverse engineering or static inspection of native binaries (ELF, PE32, PE32+, Mach-O, DOS MZ/COM).
- Dissecting managed .NET PE/CLI assemblies, Unity IL2CPP binaries, or CPython `.pyc` bytecode.
- Inspecting Android APK containers, Dalvik DEX classes, HarmonyOS `.hap`/`.hsp`/`.app` packages, or connected ADB devices.
- Unpacking Electron ASAR archives, ISO 9660 images, or deobfuscating JavaScript bundles.
- Disassembling WebAssembly (`.wasm`) or Ethereum Virtual Machine (`.evm`) bytecode.
- Carving embedded firmware images, UBI flash, UEFI NVRAM, and Android `super` partitions.
- Extracting semantic signatures for endogenous Knowledge Vault learning.

### Negative Deflection (When NOT to Use)
- **Do not use for live exploit execution or payload delivery** — Use sandboxed verification.
- **Do not use for active network vulnerability scanning** — Inspection is strictly passive and offline.
- **Do not use for generic line text diffing** — Use standard Git diff or `difflib`.
- **Do not use for multi-provider comparison without inspection** — Use [differential-facet-verifier](../differential-facet-verifier/SKILL.md).
- **Do not use for code obligation tracking without evidence** — Use [reconstruction-obligation-ledger](../reconstruction-obligation-ledger/SKILL.md).

---

## 2. Operational Progression (The Shu Stages)

| Stage | Name | Key Activity | Completion Gate |
|---|---|---|---|
| **1** | **Detect & Route** | Inspect magic bytes and container headers; resolve target to one of 14 artifact categories. | Artifact identity resolved with SHA-256 digest and valid kind. |
| **2** | **Dissect & Probe** | Dispatch inspection through specialized domain engines; enforce operational budgets and isolation. | Facets populated with explicit 3-valued availability status. |
| **3** | **Extract Signatures** | Distill semantic signatures (selectors, channels, P/Invoke, imports/exports) into normalized records. | Signatures extracted with deterministic canonical digests. |
| **4** | **Differential Audit** | If multiple providers are specified, execute differential comparison via [differential-facet-verifier](../differential-facet-verifier/SKILL.md). | DifferentialReport emitted with `rep:<sha256>` digest. |
| **5** | **Seal & Distill** | Mint `ev:<sha256>` evidence and distill signatures into dual-file Knowledge Vault items via [reconstruction-obligation-ledger](../reconstruction-obligation-ledger/SKILL.md). | Dual-file `.harness/knowledge/<ki_id>/` committed with Isnad. |

---

## 3. Diagnostic Coaching Scorecards

| Dimension | Pass Condition | Fail Symptom | Repair Action |
|---|---|---|---|
| **Facet Conflation Guard** | Empty facet has explicit `{ available: true }` | Missing/empty facet treated as 0 occurrences | Force `state: unknown`, attach non-empty reason |
| **Absence Claimability Guard** | `absence_claimable == True` before claiming absence | Absence claimed when `truncated == True` or coverage incomplete | Downgrade facet to `unknown` with limitation reason |
| **PE Disambiguation Guard** | Inspect Optional Header Directory #14 (CLR RVA) | Managed .NET routed to native decompiler or vice versa | Check CLR RVA > 0: if true, route to `rea_managed_runtime` |
| **Offline Execution Guard** | Target is never executed or contacted | Outbound socket connection or process spawn of target code | Enforce offline static inspection and passive observation only |
| **Secret Scrubbing Guard** | No sensitive tokens persisted to Knowledge Vault | Authorization headers or tokens written to `summary.md` | Redact credential strings prior to vault commit |

---

## 4. CLI Execution Seam

Execute via the unified `harness` CLI:

```bash
# Auto-detect artifact and print unified dissection envelope
harness rea inspect target_binary

# List all REA tools grouped by artifact category
harness rea list

# Probe external reverse-engineering binary availability
harness rea providers

# Extract semantic signatures layer only
harness rea signatures target_binary --json

# Multi-provider differential comparison
harness rea diff target_binary --providers ghidra,hopper

# Endogenous learning into Knowledge Vault and ROL ledger
harness rea learn target_binary --dry-run
```

Or execute via the co-located runner scripts (standalone stdlib forensics + unified REA gateway):

```bash
python scripts/rea_toolkit_engine.py inspect target_binary --sanitize-paths
python scripts/re_triage.py triage target_or_dir --html triage_brief.html
python scripts/re_triage.py entropy target_binary
python scripts/re_triage.py strings target_binary
python scripts/re_triage.py yara target_binary --rules rules.yar
python scripts/re_triage.py sarif-export triage_out.json
python scripts/re_triage.py kg-export triage_out.json
python scripts/re_triage.py view triage_out.json --collection strings_iocs
python scripts/re_triage.py bundle-pack triage_1.json triage_2.json -o bundle.json
python scripts/re_triage.py bundle-inspect bundle.json --filter-kind wasm
python scripts/binary_forensics.py inspect target_binary
python scripts/binary_forensics.py wasm module.wasm
python scripts/binary_forensics.py evm contract.hex
python scripts/binary_forensics.py unwind target_binary
python scripts/binary_forensics.py rich-header target_pe.exe
python scripts/binary_forensics.py load-config target_pe.exe
python scripts/binary_forensics.py initializers target_binary
python scripts/binary_forensics.py core-dump target.core
python scripts/binary_forensics.py driver-info target_driver
python scripts/binary_forensics.py match-functions build1 build2
python scripts/binary_forensics.py sbom target_binary --format cyclonedx
python scripts/package_release_audit.py inspect target_package
python scripts/package_release_audit.py diff-dirs release_v1 release_v2
python scripts/package_release_audit.py audit-exposure release_dir
python scripts/firmware_forensics.py image firmware.bin
python scripts/firmware_forensics.py carve flash.bin
python scripts/firmware_forensics.py boot boot.img
python scripts/firmware_forensics.py arch-candidates blob.bin
python scripts/firmware_forensics.py fit image.itb
python scripts/firmware_forensics.py ubi flash.ubi
python scripts/firmware_forensics.py nvram vars.fd
python scripts/firmware_forensics.py gpu-shader shader.spv
python scripts/firmware_forensics.py vectors firmware.bin --arch armv7e-m --base-address 0x08000000 --svd chip.svd
python scripts/firmware_forensics.py dtb board.dtb
python scripts/firmware_forensics.py image4 kernel.img4
python scripts/data_debug_forensics.py dwarf target_elf
python scripts/data_debug_forensics.py beam module.beam
python scripts/data_debug_forensics.py sqlite app.db
python scripts/data_debug_forensics.py ips crash.ips
python scripts/data_debug_forensics.py api-diff openapi.json traffic.har
python scripts/data_debug_forensics.py capture trace.saz
python scripts/data_debug_forensics.py asset texture.dds
python scripts/data_debug_forensics.py evtx Security.evtx
python scripts/data_debug_forensics.py pcap capture.pcapng
python scripts/data_debug_forensics.py ntfs mft.bin
python scripts/data_debug_forensics.py audit-log audit.log
python scripts/bundle_model_audit.py model model.gguf
python scripts/bundle_model_audit.py pickle-audit checkpoint.pt
python scripts/bundle_model_audit.py electron-fuses electron_app
python scripts/bundle_model_audit.py standalone bundled_app
python scripts/bundle_model_audit.py godot-pck game.pck
python scripts/deobf_capa_audit.py capabilities target_binary
python scripts/deobf_capa_audit.py deobf sample.bin --chain base64,xor --key-hex 5a
python scripts/deobf_capa_audit.py struct-diff left_sample right_sample --html diff.html
```

Structured refusals follow REA v7.0 `TargetFailure` (`failure_kind` in 10 kinds, `retry_class` only) and `BudgetExceededError` (`parameter`, `effective_value`, optional `required_value`).

---

## Anti-Patterns

- **Target Code Execution** — Running or executing untrusted target binaries, `.dll`, or `.pyc` in-process during discovery or inspection.
- **Facet Conflation** — Conflating an unobserved or undeclared facet with zero occurrences (`[]`), creating false negative claims.
- **Premature Absence Claim** — Asserting that an entity is absent when operational budgets truncated traversal or decompiler output.
- **Provider Text False Contradiction** — Equating raw provider formatting syntax differences with genuine binary semantic divergence.
- **Secret Bleed into Vault** — Writing raw embedded API keys or session credentials into permanent Knowledge Vault items.

---

## 5. References & Sibling Skills

- Companion Summary Card: [CARD.md](CARD.md)
- Artifact Routing Matrix: [references/routing-matrix.md](references/routing-matrix.md)
- Facet Availability Semantics: [references/facet-semantics.md](references/facet-semantics.md)
- Multi-Provider Comparison: [differential-facet-verifier](../differential-facet-verifier/SKILL.md)
- Evidence & Obligation Ledger: [reconstruction-obligation-ledger](../reconstruction-obligation-ledger/SKILL.md)
- CLI Flags & Output Schemas: [CLI Reference](../../../docs/CLI_REFERENCE.md)
- Core Architecture & Safety Invariants: [Architecture](../../../docs/ARCHITECTURE.md)

