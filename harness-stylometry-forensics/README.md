# Stylometric Authorship, Watermark & Rhetorical Veracity Forensics Harness (`harness-stylometry-forensics`)

## Mission

Execute pure-stdlib linguistic fingerprinting, probabilistic authorship attribution (Kilgariff Chi-squared, Rolling Delta, Craig's Zeta, seeded Impostors), invisible Unicode & Z-score watermark decoding, Normalized Trust Score (NTS) veracity auditing, and rhetorical contradiction checks tracked as tamper-evident `stylo_core` evidence bundles.

## Use Cases

- **Use Case 1:** Fingerprint unknown prose or `records/1` payloads, rank candidate authors with Chi-squared + Craig Zeta contrast, detect mid-document ghostwriting shifts via Rolling Delta, and verify claimed authorship with the seeded Impostors Method.
- **Use Case 2:** Screen documents for invisible zero-width/bidi Unicode watermarks, low-burstiness synthetic prose (NTS + SDA model-family vectors), deceptive rhetorical qualifiers, and internal claim contradictions before fusing findings into `harness-knowledge-graph`.

## Out of Scope

- Do NOT use for Native ELF/PE/APK binary disassembly or YARA malware triage (use harness-reverse-engineering)
- Do NOT use for Active DNS/RDAP/VirusTotal OSINT collection or managed case custody (use harness-osint)
- Do NOT use for Formal SWI-Prolog `.dialog` transitive closures or SHACL-AF ontology policy filtering (use harness-ontology-spider)

## Lineage

| Field | Value |
|---|---|
| Source Origin | `SME (Lawnmower Man v3.0.1) — src/scribe, gatekeeper_logic, stetho_scan, synthetic_source_auditor, behavior_audit, logic_auditor` |
| ICM Form | `record_library` |
| Core Package | `stylo_core` |

## Quick Start

Run directly inside `harness-stylometry-forensics`:

```powershell
python _tools/audit_docs.py
python -m pytest -q tests
python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py run-pipeline fixtures/stylo_manifest.json --detail summary
```

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `icm-workspace-architect` | [SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md) | [CARD.md](.agents/skills/icm-workspace-architect/CARD.md) |
| `stylometric-authorship-forensics` | [SKILL.md](.agents/skills/stylometric-authorship-forensics/SKILL.md) | [CARD.md](.agents/skills/stylometric-authorship-forensics/CARD.md) |
| `synthetic-watermark-veracity` | [SKILL.md](.agents/skills/synthetic-watermark-veracity/SKILL.md) | [CARD.md](.agents/skills/synthetic-watermark-veracity/CARD.md) |
| `rhetorical-contradiction-audit` | [SKILL.md](.agents/skills/rhetorical-contradiction-audit/SKILL.md) | [CARD.md](.agents/skills/rhetorical-contradiction-audit/CARD.md) |
