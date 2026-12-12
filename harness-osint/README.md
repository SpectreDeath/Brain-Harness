# OSINT Investigations, Public Record Discovery & Multi-Channel Attribution Harness (`harness-osint`)

## Mission

Conduct passive open-source intelligence investigations across public DNS/RDAP/CT logs, web archives, multi-platform social channels, public record registries, and offline media metadata with Isnad chain-of-custody and 3-valued evidence bundles.

## Use Cases

- **Use Case 1:** Audit public infrastructure (RDAP/DoH DNS/crt.sh CT logs/ASN), historical Wayback/RSS feeds, and offline media EXIF/XMP/PDF metadata into tamper-evident ev:<sha256> and evidence_format=2 case bundles.
- **Use Case 2:** Discover and cross-reference primary public records, social/repo channels, and video transcripts while separating verified primary sources from inferred entity-pivot hypotheses.

## Out of Scope

- Do NOT use for Credential stuffing, private-account intrusion, CAPTCHA bypass, or active vulnerability exploitation
- Do NOT use for Live ADS-B/AIS planetary globe telemetry rendering (use harness-geospatial-gis)
- Do NOT use for Native binary/firmware disassembly or kernel driver forensics (use harness-reverse-engineering)

## Scope Notes

"Passive" here means read-only collection of public material. Tier 1 (public web APIs) and the offline parsers are the default. The Tier 2 CloakBrowser backend in `agent-reach-browser-bridge` is an explicit opt-in, used only to render public pages that need JavaScript. It stays read-only: no logins, no CAPTCHA solving, and no use to get around an access control. Anything that needs those belongs under the Out of Scope list above. To turn Tier 2 off entirely, remove it from the bridge's backend cascade.

## Reverse-Engineering Handoff

This harness and `harness-reverse-engineering` hand work to each other by hand; there is no typed port edge between them in the catalog.

- **OSInt to RE:** when an investigation turns up a binary, firmware image, or package (for example a file hash found in a case), stop here and pass that file to `harness-reverse-engineering`. Cite the case's `ev:<sha256>` envelope ID or `case:` bundle ID next to the file's SHA-256 so the sample's origin is on file.
- **RE to OSInt:** public-record, domain, or account leads found while dissecting a binary (embedded URLs, certificates, handles) come back here as new case inputs.
- **Not wired:** neither side ingests the other's output automatically. Both sides are separate evidence systems, so treat each handoff as a citation, not a merge.

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `0cee449` |
| Spawn ID | `spawn_harness-osint_7ae99910` |
| Graph Source | `cluster_04_external_repo_bridge_forge (cohesion=0.10, bridges=15)` |
| ICM Form | `record_library` |

## Quick Start

Run from this harness directory (or via Prime's `.venv\Scripts\harness.exe` if not on PATH):

```powershell
harness dock inspect .
harness dock run harness-osint validate
harness dock run harness-osint audit-docs
harness dock run harness-osint icm-audit
harness dock run harness-osint icm-links
harness icm audit .
harness icm links .
```

Without an activated venv, standalone doc verification also runs directly via `python _tools/audit_docs.py`.

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `icm-workspace-architect` | [SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md) | [CARD.md](.agents/skills/icm-workspace-architect/CARD.md) |
| `agent-reach-browser-bridge` | [SKILL.md](.agents/skills/agent-reach-browser-bridge/SKILL.md) | [CARD.md](.agents/skills/agent-reach-browser-bridge/CARD.md) |
| `discovery-index-scout` | [SKILL.md](.agents/skills/discovery-index-scout/SKILL.md) | [CARD.md](.agents/skills/discovery-index-scout/CARD.md) |
| `youtube-transcript-fetcher` | [SKILL.md](.agents/skills/youtube-transcript-fetcher/SKILL.md) | [CARD.md](.agents/skills/youtube-transcript-fetcher/CARD.md) |
| `structured-data-scout` | [SKILL.md](.agents/skills/structured-data-scout/SKILL.md) | [CARD.md](.agents/skills/structured-data-scout/CARD.md) |
| `epistemic-isnad-audit` | [SKILL.md](.agents/skills/epistemic-isnad-audit/SKILL.md) | [CARD.md](.agents/skills/epistemic-isnad-audit/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki_20260923_ethical_hacker_networking` | Practical Networking for Ethical Hacking: Protocol Encapsulation, Tri-State Recon, and 7-Layer Fault Isolation | `security_and_forensics` | `VERIFIED` |
| `ki_self_20260922_03` | Strict Directed Graph Reachability & YAML Frontmatter Precedence in Skill Knowledge Graphs | `agent_orchestration/skills` | `VERIFIED` |
| `ki-shim-mcp-client-namespacing-and-local-discovery` | Shim: Collision-Checked MCP Client Namespacing, Parallel Local Endpoint Discovery & Env-Ref Config | `agent_orchestration` | `VERIFIED` |
| `ki_self_20261109_01_bounded_bfs_explanation_provenance` | Bounded BFS Explanation Provenance | `data_structures` | `VERIFIED` |
| `ki_agent_reach_unified_envelope_taxonomy` | Schema v1 Result Envelope & Granular Error Classification for Agent Loops | `integration_and_io` | `VERIFIED` |
| `ki_agent_reach_layered_backend_fallback` | Deterministic Multi-Tier Backend Fallback Cascades | `integration_and_io` | `VERIFIED` |

## OSINT Case Manager & Browser Console

`harness-osint` includes a hash-chained, **in-place** multi-source investigation Case Manager (`osint_core.case_manager`) and a zero-dependency localhost console (`osint_core.case_dashboard` on `http://127.0.0.1:8767/`):

- **Zero Repo Import / In-Place Storage:** Connects directly to external directories, drives, network shares, and locally synced cloud folders (`source-add`, `source-list`, `source-remove`); blocks writing or importing case/evidence data inside the git repository unless `--allow-in-repo` is passed.
- **Multi-Source Federation & Read-Only Guards:** Mount multiple external sources at once (`--cases-dir` repeatable or persisted in `~/.harness_osint/sources.json`), enforce `read_only` vs `read_write` per source, and edit cases directly where they live.
- **Structured Lifecycle, Subjects & Tasks:** `case-create`, `case-list`, `case-show`, `case-status`, `case-add-evidence` (`in_place_reference`), `case-note`, `case-add-entity`, `case-task`
- **Cross-Source Reasoning, Search, Audit & Export:** `case-reason` (`osint_core.cross_source_reasoner` correlates entities, loose capture drops, notes, hashes & open leads across every connected source), `case-search`, `case-audit` (`--rebuild-index`), `case-export` (Markdown + dark-mode HTML dossier & in-source `_records/` sync), `case-dashboard` (`127.0.0.1:8767`)
