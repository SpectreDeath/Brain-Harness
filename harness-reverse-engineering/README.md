# Software Reverse Engineering & Obligation Verification Harness (`harness-reverse-engineering`)

## Mission

Passively dissect native binaries, managed assemblies, APKs, JS/WASM/EVM bundles, and firmware via REA and govern behavioral reconstruction obligations through immutable CanonicalEvidence and ROL proofs.

## Use Cases

- **Use Case 1:** Passively dissect native/managed binaries (unwind ranges, Rich/LoadConfig, core dumps, drivers), packages, firmware/boot/GPU containers (DTB/DTBO, vector tables, Image4, UEFI `_FVH`, UF2, iHex/SREC, SquashFS carving, Android boot/vbmeta/sparse, MCUboot, uImage/FIT, CPU/load-base candidates, SPIR-V/DXIL), debug/crash/log/asset artifacts (DWARF, BEAM, SQLite RO, `.ips`, API-HAR diff, EVTX, PCAP/JA3, NTFS `$MFT`), AI models & standalone bundles (GGUF, safetensors, pickle AST, Electron fuses, `.NET`/Node SEA/Deno/Bun/Godot/IL2CPP), plus CAPA-lite/XOR deobf/recursive structural diff via `re_triage.py`, `binary_forensics.py`, `package_release_audit.py`, `firmware_forensics.py`, `data_debug_forensics.py`, `bundle_model_audit.py`, and `deobf_capa_audit.py`.
- **Use Case 2:** Ingest multi-provider dissection dossiers and `rea-directory-tree` v1 release diffs into ROL v2 with strict 3-valued facet availability, `--check-owners` applicability, and `ReconstructionProof` verification.

## Out of Scope

- Do NOT use for Mantis commit-history SAST triage or active network port scanning (use harness-security-forensics)
- Do NOT use for Executing untrusted target binaries or live exploit payloads in-process
- Do NOT use for Unreviewed silent writes into Prime .harness/knowledge/ without isnad closure

## OSInt Handoff

This harness and `harness-osint` hand work to each other by hand; there is no typed port edge between them in the catalog.

- **OSInt to RE:** `harness-osint` sends over binaries, firmware images, and packages found during an investigation. Record the case's `ev:<sha256>` envelope ID or `case:` bundle ID next to the sample's SHA-256 when you open obligations, so the provenance of the sample is on file.
- **RE to OSInt:** public-record, domain, or account leads found while dissecting a binary (embedded URLs, certificates, handles) go to `harness-osint` as new case inputs.
- **Not wired:** neither side ingests the other's output automatically. Treat each handoff as a citation, not a merge.

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `c1fa37b` |
| Spawn ID | `spawn_harness-reverse-engineering_dc4bd473` |
| Graph Source | `cluster_09_mantis_security_review (cohesion=0.20, bridges=16)` |
| ICM Form | `pipeline` |

## Quick Start

Run from this harness directory (or via Prime's `.venv\Scripts\harness.exe` if not on PATH):

```powershell
harness dock inspect .
harness dock run harness-reverse-engineering validate
harness dock run harness-reverse-engineering audit-docs
harness dock run harness-reverse-engineering icm-audit
harness dock run harness-reverse-engineering icm-links
harness icm audit .
harness icm links .
```

Without an activated venv, standalone doc verification also runs directly via `python _tools/audit_docs.py`.

Deep references: [CONTEXT.md](CONTEXT.md), [CLI Reference](docs/CLI_REFERENCE.md), [Architecture & Invariants](docs/ARCHITECTURE.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `icm-workspace-architect` | [SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md) | [CARD.md](.agents/skills/icm-workspace-architect/CARD.md) |
| `rea-reverse-engineering` | [SKILL.md](.agents/skills/rea-reverse-engineering/SKILL.md) | [CARD.md](.agents/skills/rea-reverse-engineering/CARD.md) |
| `reconstruction-obligation-ledger` | [SKILL.md](.agents/skills/reconstruction-obligation-ledger/SKILL.md) | [CARD.md](.agents/skills/reconstruction-obligation-ledger/CARD.md) |
| `differential-facet-verifier` | [SKILL.md](.agents/skills/differential-facet-verifier/SKILL.md) | [CARD.md](.agents/skills/differential-facet-verifier/CARD.md) |
| `epistemic-isnad-audit` | [SKILL.md](.agents/skills/epistemic-isnad-audit/SKILL.md) | [CARD.md](.agents/skills/epistemic-isnad-audit/CARD.md) |
| `crafting-skills` | [SKILL.md](.agents/skills/crafting-skills/SKILL.md) | [CARD.md](.agents/skills/crafting-skills/CARD.md) |

## Seeded Knowledge Items

Core reverse-engineering and bounded-IPC items are seeded alongside cross-cluster graph bridge items from `cluster_09_mantis_security_review` (see [PROVENANCE.md](docs/PROVENANCE.md)):

| KI ID | Title | Domain | Role | Isnad |
|---|---|---|---|---|
| `ki-rea-reconstruction-obligations` | Reconstruction Obligation Ledgers & Canonical Evidence Records | `security_and_forensics/reverse_engineering` | Core Domain KI | `VERIFIED` |
| `ki-rea-facet-availability-semantics` | Differential Facet Availability Semantics & Multi-Provider Comparison | `security_and_forensics/reverse_engineering` | Core Domain KI | `VERIFIED` |
| `ki_20261023_rea_04` | Static Native Boundary Mapping for Managed CLI/PE Runtimes | `security_and_forensics` | Core Domain KI | `VERIFIED` |
| `ki_20261023_rea_03` | Bounded Worker Control Framing and NUL-Delimited IPC Streams | `infrastructure_and_runtime` | Core IPC KI | `VERIFIED` |
| `ki_solla_contract_first_medallion_lakehouse` | Open Data Contracts and Contract-First Medallion Lakehouse Engineering | `data_engineering` | Graph Bridge | `VERIFIED` |
| `ki_self_20260924_02` | Dual-Silo CLI Consolidation, Slotted Domain Engine Architecture, and IoC Service Elevation (discovery-index-scout) | `data_engineering` | Graph Bridge | `VERIFIED` |
