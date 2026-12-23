---
schema: "harness_card/1"
name: "harness-reverse-engineering"
domain: "reverse_engineering"
icm_form: "pipeline"
version: "1.0.0"
cli: ".agents/skills/rea-reverse-engineering/scripts/re_triage.py"
capabilities: ["elf_pe_wasm_triage", "entropy_and_strings", "yara_scan", "sarif_export"]
requires_ports: ["json/any"]
provides_ports: ["envelope/1", "bundle/2", "kg_triples/1", "sarif/2.1.0"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider", "harness-security-forensics"]
delegates_to: ["harness-security-forensics"]
invariants: ["Zero Target Execution", "SARIF Handshake"]
---

```ascii
┌─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-reverse-engineering                                                                                                                                                                                                                  │
│ Category: reverse_engineering                                                                                                                                                                                                                       │
│ Version: 1.0.0                                                                                                                                                                                                                                      │
│ Invocation: python .agents/skills/rea-reverse-engineering/scripts/re_triage.py                                                                                                                                                                      │
│ Triggers: "reverse-engineering", "binary", "elf", "pe", "apk", "wasm", "firmware", "sarif"                                                                                                                                                          │
│ Requires: "json/any"                                                                                                                                                                                                                                │
│ Provides: "envelope/1", "bundle/2", "kg_triples/1", "sarif/2.1.0"                                                                                                                                                                                   │
│ Target: Passively inspect headers, symbols, entropy, strings, packages, and firmware via pure-stdlib _tools/re_core (no native disassembler or decompiler is bundled), evaluate pre-built ROL v2 certificates, and export SARIF 2.1.0 / KG triples. │
└─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Software Reverse Engineering & Obligation Verification Harness (`harness-reverse-engineering`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Passively inspect headers, symbols, entropy, strings, packages, and firmware via pure-stdlib _tools/re_core (no native disassembler or decompiler is bundled), evaluate pre-built ROL v2 certificates, and export SARIF 2.1.0 / KG triples.
- **Epistemic Stance:** Strict passive static triage: inspect ELF/PE/WASM/HAR bytes cleanly without executing target binaries; export SARIF 2.1.0 for security correlation.
- **ICM Form:** `pipeline` | **Core Package:** `re_core`

### Use Cases

- **Use Case 1:** Passively dissect native/managed binaries (unwind ranges, Rich/LoadConfig, core dumps, drivers), packages, firmware/boot/GPU containers (DTB/DTBO, vector tables, Image4, UEFI `_FVH`, UF2, iHex/SREC, SquashFS carving, Android boot/vbmeta/sparse, MCUboot, uImage/FIT, CPU/load-base candidates, SPIR-V/DXIL), debug/crash/log/asset artifacts (DWARF, BEAM, SQLite RO, `.ips`, API-HAR diff, EVTX, PCAP/JA3, NTFS `$MFT`), AI models & standalone bundles (GGUF, safetensors, pickle AST, Electron fuses, `.NET`/Node SEA/Deno/Bun/Godot/IL2CPP), plus CAPA-lite/XOR deobf/recursive structural diff via `re_triage.py`, `binary_forensics.py`, `package_release_audit.py`, `firmware_forensics.py`, `data_debug_forensics.py`, `bundle_model_audit.py`, and `deobf_capa_audit.py`.
- **Use Case 2:** Evaluate pre-built ROL v2 certificates via library module `re_core.rol_v2` (no standalone `rol_engine.py` or `facet_engine.py` CLI ships here) and diff `rea-directory-tree` v1 release trees via `package_release_audit.py diff-dirs`.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Intake & Format Detect** | Hash binary, check bounds, and detect ELF/PE/APK/WASM headers | `envelope/1` | Valid ev:<sha256> envelope and bounded header parse |
| **Stage 2: Static Extraction** | Run entropy windows, ASCII/UTF-16 strings, and YARA rules | `static_facets` | Zero target execution; decompressed zip/archive guarded |
| **Stage 3: Envelope & Bundle Seal** | Seal canonical envelopes into tamper-evident bundles and verify integrity | `re_core.evidence_bundle/2` | Checksum integrity verified; coverage declared |
| **Stage 4: Export SARIF & KG** | Emit sarif/2.1.0 to security-forensics and kg_triples/1 | `sarif/2.1.0` | Valid SARIF 2.1.0 and KG triples emitted |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/rea-reverse-engineering/scripts/re_triage.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `triage fixtures/sample_minimal.elf` | Emits `envelope/1` |
| `triage` | `python .agents/skills/rea-reverse-engineering/scripts/re_triage.py triage` | Auto-detect file or directory kind, run specialist parser + heuristics, and emit canonical envelope. |
| `entropy` | `python .agents/skills/rea-reverse-engineering/scripts/re_triage.py entropy` | Analyze byte entropy, packing markers, and polyglot offsets. |
| `strings` | `python .agents/skills/rea-reverse-engineering/scripts/re_triage.py strings` | Extract ASCII/UTF-16LE strings and redacted network/secret IOCs. |
| `yara` | `python .agents/skills/rea-reverse-engineering/scripts/re_triage.py yara` | Run optional YARA rules or report honest unavailable facet if yara-python is absent. |
| `sarif-export` | `python .agents/skills/rea-reverse-engineering/scripts/re_triage.py sarif-export` | Project security/exposure/pickle/capability/fuse facets into SARIF 2.1.0 JSON. |
| `kg-export` | `python .agents/skills/rea-reverse-engineering/scripts/re_triage.py kg-export` | Emit Knowledge Graph triples linking artifact, capabilities, IOCs, imports & SBOMs. |
| `view` | `python .agents/skills/rea-reverse-engineering/scripts/re_triage.py view` | Page & project collections from a retained evidence envelope offline. |
| `bundle-pack` | `python .agents/skills/rea-reverse-engineering/scripts/re_triage.py bundle-pack` | Pack multiple verified canonical envelopes into a tamper-evident evidence_format=2 bundle. |
| `bundle-inspect` | `python .agents/skills/rea-reverse-engineering/scripts/re_triage.py bundle-inspect` | Verify integrity and inspect/filter a packed evidence_format=2 bundle. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`sarif/2.1.0`) | `harness-security-forensics` | sarif-export -> ingest-sarif: Correlate static binary YARA/entropy findings via SARIF 2.1.0 |
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse reconstructed binary call/string triples into KG |
| `->PRECEDES` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Query exported binary artifact and capability triples via ontology spider |

## Anti-Patterns

- **Do NOT use for `commit_diff_sast`** — Mantis commit-history SAST triage and patch auditing belong to harness-security-forensics. (Delegate to `harness-security-forensics`)
- **Do NOT use for `binary_execution`** — Never execute untrusted target binaries or live exploit payloads in-process. (Hard Refusal)

## Mandatory Invariants Checklist

- [ ] **Zero Target Execution**: Strictly passive byte/structure parsing; never spawn untrusted binaries.
- [ ] **SARIF Handshake**: Export static binary findings as standard sarif/2.1.0.
