# Software Reverse Engineering & Obligation Verification Harness (`harness-reverse-engineering`)

## Mission

Passively dissect native binaries, managed assemblies, APKs, JS/WASM/EVM bundles, and firmware via REA and govern behavioral reconstruction obligations through immutable CanonicalEvidence and ROL proofs.

## Use Cases

- **Use Case 1:** Dissect binaries, bytecode, or bundles passively via harness rea inspect and extract deterministic semantic signatures.
- **Use Case 2:** Ingest multi-provider dissection dossiers into ROL with strict 3-valued facet availability, differential comparison, and ReconstructionProof verification.

## Out of Scope

- Do NOT use for Mantis commit-history SAST triage or active network port scanning (use harness-security-forensics)
- Do NOT use for Executing untrusted target binaries or live exploit payloads in-process
- Do NOT use for Unreviewed silent writes into Prime .harness/knowledge/ without isnad closure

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

Deep references: [CONTEXT.md](CONTEXT.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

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

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki-rea-reconstruction-obligations` | Reconstruction Obligation Ledgers & Canonical Evidence Records | `security_and_forensics/reverse_engineering` | `VERIFIED` |
| `ki-rea-facet-availability-semantics` | Differential Facet Availability Semantics & Multi-Provider Comparison | `security_and_forensics/reverse_engineering` | `VERIFIED` |
| `ki_20261023_rea_04` | Static Native Boundary Mapping for Managed CLI/PE Runtimes | `security_and_forensics` | `VERIFIED` |
| `ki_solla_contract_first_medallion_lakehouse` | Open Data Contracts and Contract-First Medallion Lakehouse Engineering | `data_engineering` | `VERIFIED` |
| `ki_self_20260924_02` | Dual-Silo CLI Consolidation, Slotted Domain Engine Architecture, and IoC Service Elevation (discovery-index-scout) | `data_engineering` | `VERIFIED` |
| `ki_20261023_rea_03` | Bounded Worker Control Framing and NUL-Delimited IPC Streams | `infrastructure_and_runtime` | `VERIFIED` |
