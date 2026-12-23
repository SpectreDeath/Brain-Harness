# Architecture & Invariants: `harness-reverse-engineering`

Links: [README](../README.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

## 1. Deep-Module Layered Topology

`harness-reverse-engineering` separates **governance & skill contracts** from **pure-stdlib forensic parsing** through `_tools/re_core/`:

1. **Skill CLI Adapters (`.agents/skills/*/scripts/`)** — Thin `click` wrappers handling CLI flags, stream setup (`configure_utf8_streams`), `@guarded` exception serialization, and path sanitization.
2. **Core Forensic Seam (`_tools/re_core/`)** — Pure Python 3.11+ standard library modules with **zero `harness.*` imports** and **zero third-party runtime dependencies**, allowing every parser and core unit suite to execute identically inside Prime's `.venv` or standalone Python 3.13.
3. **Library Governance & Lineage Verification (`re_core/rol_v2.py`, `isnad_audit.py`)** — Pure-stdlib `re_core/rol_v2.py` evaluates pre-built ROL v2 certificate dicts (no standalone `rol_engine.py` or `facet_engine.py` CLI ships in this harness), `re_core/envelope.py` normalizes dossiers, and `isnad_audit.py` verifies lineage integrity (`lineage_integrity_only`, `claim_truth_verified: false`).

### Acyclic Module Dependency Rules inside `_tools/re_core/`

- **Foundation Layer:** `io_guard.py`, `envelope.py`, `directory_identity.py`, `html_brief.py` (no upward domain imports).
- **Domain Parsers Layer:**
  - Native: `binary_forensics.py` (`_bin_elf`, `_bin_pe`, `_bin_macho`, `_bin_sbom`, `_bin_wasm`, `_bin_evm`) and `native_deep.py` (`_nat_unwind`, `_nat_meta`, `_nat_core_match`).
  - Packages & Diffs: `package_audit.py` (`_pkg_archives`, `_pkg_runtimes`, `_pkg_iso9660`) and `release_diff.py`.
  - Firmware & Shaders: `firmware_forensics.py` (`_fw_dtb`, `_fw_vectors`, `_fw_containers`) and `firmware_carve.py` (`_fw_carve`, `_fw_boot`, `_fw_gpu`, `_fw_ubi`, `_fw_romfs`). Note `_fw_boot.py` reuses `_fw_dtb.parse_fdt_blob` directly rather than duplicating FDT parsing, and `_fw_romfs.py` provides passive Linux `-rom1fs-` superblock/word-checksum validation, iterative cycle/depth bounds, passive symlink/hardlink target extraction, device/FIFO/socket omissions, trailing-byte partial coverage, and `has_romfs_magic` auto-routing in `triage.py`.
  - Debug, Data, Logs, Models & Bundles: `data_debug_forensics.py` (`_dd_dwarf`, `_dd_beam`, `_dd_sqlite_ips_assets`, `_dd_web_captures`), `forensic_logs.py` (`_log_evtx`, `_log_pcap`, `_log_ntfs`, `_log_audit_unix`), `model_audit.py` (`_ml_models`, `_ml_pickle`), `bundle_audit.py` (`_bnd_electron`, `_bnd_standalone`, `_bnd_games`). Notice `_dd_dwarf.py` reuses `_bin_elf`, `_bin_pe`, and `_bin_macho` section extraction directly.
- **Orchestration & Interchange Layer:** `triage.py`, `structural_diff.py`, `capability_deobf.py`, `ecosystem_bridges.py`, and `rol_v2.py`. Lower layers never import `triage.py`, keeping the package graph strictly acyclic.

---

## 2. Hard Non-Negotiable Safety & Epistemic Invariants

| Guardrail | Enforcement Mechanism |
|---|---|
| **Passive / Zero Execution** | No inspected ELF/PE/Mach-O/WASM/EVM, Python `.pkl`/`.pyc`/`.pt`, `.deb` maintainer script, `.hap`/`.hsp`/`.app` HarmonyOS bundle, PyInstaller payload, or Flash stream is ever executed, imported, `dlopen`ed, mounted, or extracted to disk. |
| **3-Valued Facet Semantics** | Every facet separates `available`, `absent`, and `unknown`. Absence (`state == "absent"`) is claimable **only** when `coverage.status == "complete"`, `truncated == False`, and `omitted_count == 0`. Unavailable facets (`state == "unknown"`) always require a non-empty `reason`. |
| **SQLite Immutable Read-Only** | `inspect_sqlite` opens target databases exclusively via `file:...?mode=ro&immutable=1`, never creating `-wal`/`-shm` side effects, and flags pre-existing `-wal` files in `limitations`. |
| **XXE & Archive Traversal Defense** | `safe_parse_xml` rejects `<!DOCTYPE`/`<!ENTITY>` before XML parsing across CMSIS-SVD, `.nuspec`, `.vsixmanifest`, `AndroidManifest`, and macOS XAR TOCs; ZIP/ISO/SAZ/Playwright/Harmony readers enforce cycle/depth limits, `..`/drive/root paths (`Zip-Slip`), and `max_member_bytes` before decompressing. |
| **Mandatory Secret & Keybag Redaction** | Image4 `keybag` bytes are never copied into facets/errors and `IM4R` values stay `"redacted"`; HAR/`.saz`/Playwright/`qlog` headers, EVTX tokens, PCAP URIs, model metadata, extracted strings, XOR crib hits, and release-exposure findings pass through `_EXPOSURE_RULES` redaction before serialization. |
| **Portable Path Sanitization** | `sanitize_path()` strips machine drive letters, UNC prefixes, and home paths across envelopes, ELF `NT_FILE` core maps, and `TargetFailure` payloads. |
| **ROL v2 Proof Applicability** | `rol_v2.py` enforces live `owner_sha256` verification (`--check-owners`), blocks closure on unresolved `dependency_obligation_ids` or `residual_unknown_ids`, refuses closing `process`/`protocol` obligations with `static` evidence, and rejects duplicate `(obligation_id, owner_path)` contradictions. |

---

## 3. Cross-Harness Interchange Contracts

- **SARIF 2.1.0 (`export_sarif_security_findings`)** — Consumed by `harness-security-forensics` or static code-scanning UIs; accepts single envelopes or `evidence_format: 2` bundles and maps exposure findings, unsafe `pickletools` opcodes, CAPA capabilities, and honored dangerous Electron fuses cleanly with sanitized locations.
- **Knowledge Graph Triples (`export_knowledge_graph_triples`)** — Consumed by `harness-knowledge-graph` / `harness-ontology-spider`; projects `artifact:<sha256>` (or `bnd:<sha256>`) nodes to URLs, IPv4 IOCs, ATT&CK capabilities, imported DLLs, and SBOM packages backed by `evidence_id` provenance.
- **Multi-Artifact Evidence Bundles (`pack_evidence_bundle` / `inspect_evidence_bundle`)** — Packs heterogeneous canonical `re_core.envelope/1` objects into a single `evidence_format: 2` document sealed with per-envelope `verify_envelope_integrity` and top-level `bundle_id` SHA-256 verification, supporting offline `kind`/`sha256`/`evidence_id` filtering and summary-first budget delivery.
- **Kernel Driver Facets (`inspect_kernel_driver_deep`)** — Designed for `harness-kernel-plugin-dev`; extracts Linux `.ko` `__ksymtab_gpl`/`modinfo` hardware aliases alongside Windows `.sys` WDM/WDF/KMDF/NDIS API classifications.
