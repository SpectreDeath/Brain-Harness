# Security Audit, Reverse Engineering & Forensics Harness (`harness-security-forensics`)

## Mission

Execute commit-history security triage, binary/bundle dissection, and multi-provider evidence verification tracked as auditable ICM finding records.

## Use Cases

- **Use Case 1:** Run commit-history and AST taint triage on a target codebase, record structured findings in records/, rebuild records/_index.md via harness icm index, and stage verified lessons.
- **Use Case 2:** Cross-check multi-provider reverse-engineering evidence dossiers with explicit facet availability semantics and network fault isolation checks.

## Out of Scope

- Do NOT use for Unauthorized offensive testing, active exploitation, or credential harvesting on external networks
- Do NOT use for Generic frontend CSS styling or full-stack web UI prototyping
- Do NOT use for Direct unreviewed writes into Prime knowledge vault or dock boundary paths

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `c1fa37b` |
| Spawn ID | `spawn_harness-security-forensics_6af6d2c7` |
| Graph Source | `cluster_09_mantis_security_review (cohesion=0.20, bridges=4)` |
| ICM Form | `record_library` |

## Quick Start

Run from this harness directory (or via Prime's `.venv\Scripts\harness.exe` if not on PATH):

```powershell
harness dock inspect .
harness dock run harness-security-forensics validate
harness dock run harness-security-forensics audit-docs
harness dock run harness-security-forensics icm-audit
harness dock run harness-security-forensics icm-links
harness icm audit .
harness icm links .
```

Without an activated venv, standalone doc verification also runs directly via `python _tools/audit_docs.py`.

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `icm-workspace-architect` | [SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md) | [CARD.md](.agents/skills/icm-workspace-architect/CARD.md) |
| `mantis-security-review` | [SKILL.md](.agents/skills/mantis-security-review/SKILL.md) | [CARD.md](.agents/skills/mantis-security-review/CARD.md) |
| `rea-reverse-engineering` | [SKILL.md](.agents/skills/rea-reverse-engineering/SKILL.md) | [CARD.md](.agents/skills/rea-reverse-engineering/CARD.md) |
| `differential-facet-verifier` | [SKILL.md](.agents/skills/differential-facet-verifier/SKILL.md) | [CARD.md](.agents/skills/differential-facet-verifier/CARD.md) |
| `ethical-hacker-networking` | [SKILL.md](.agents/skills/ethical-hacker-networking/SKILL.md) | [CARD.md](.agents/skills/ethical-hacker-networking/CARD.md) |
| `ai-red-teaming-architect` | [SKILL.md](.agents/skills/ai-red-teaming-architect/SKILL.md) | [CARD.md](.agents/skills/ai-red-teaming-architect/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki_20260908_mantis_01` | Google Mantis Decoupled Security Review Pipeline & Sandboxed Crash Verification | `security_and_forensics` | `VERIFIED` |
| `ki-rea-facet-availability-semantics` | Differential Facet Availability Semantics & Multi-Provider Comparison | `security_and_forensics/reverse_engineering` | `VERIFIED` |
| `ki_20260830_grok_03` | Sandbox Hook Write-Deny Security Boundary | `security_and_forensics` | `VERIFIED` |
| `ki_20260831_em3_01` | Pre-Execution AST Security Visitor for Dynamic Code Sandboxing | `security_and_forensics` | `VERIFIED` |
| `ki_20260913_tool_approval_03` | Interactive Tool Approval Middleware & Security Sandboxing | `security_and_forensics` | `VERIFIED` |
| `ki_mindreader_20260911_02` | External Ingestion Security Boundary Shell Pivot Pattern | `security_and_forensics` | `VERIFIED` |
