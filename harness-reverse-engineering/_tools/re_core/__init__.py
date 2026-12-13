"""re_core: deep, stdlib-only seam for passive reverse-engineering tooling.

Public surface:
  io_guard              bounded reads, TargetFailure (10 kinds), BudgetExceededError, Budgets, struct helpers
  envelope              canonical JSON, facets, coverage, envelope build/normalize
  directory_identity    rea-directory-tree v1 digests
  html_brief            XSS-safe dark-mode HTML/Mermaid briefs
  binary_forensics      ELF, PE, Mach-O, WASM, EVM bytecode parsers, hardening, SBOM/CycloneDX
  native_deep           unwind ranges, PE Rich/LoadConfig, initializers, core dumps, driver deep, fn matching
  package_audit         ZIP/APK/IPA/Harmony(.hap/.hsp/.app)/ISO9660/MSI/NSIS/ASAR/TAR/DEB/RPM/crates/pypi/pyc/jvm
  release_diff          directory identity diff & secret-scrubbed release exposure audit
  rol_v2                ROL v2 dependency DAGs, revision invalidation, authority gating
  firmware_forensics    Devicetree FDT/DTBO, Cortex-M/RISC-V vectors+SVD, Image4, UEFI _FVH/NVRAM, iHex/SREC/UF2
  firmware_carve        Binwalk carver, UBI, bootimg/vbmeta/sparse/super/OTA, uImage/FIT, MBN, ESP+NVS, bFLT, GPU
  data_debug_forensics  DWARF v2-v5, Erlang BEAM, SQLite RO, Apple IPS, API-HAR/SAZ diff, SAZ/Playwright/qlog, assets
  forensic_logs         Windows EVTX, PCAP/PCAPNG TLS/SNI/JA3, NTFS $MFT/$UsnJrnl, K8s/systemd/auditd/utmp logs
  model_audit           GGUF v2/v3, safetensors, stdlib pickletools AST security scanner
  bundle_audit          Electron fuses, .NET/Node SEA/Deno/Bun bundles, V8 cache, macOS pkg, IL2CPP/UnityFS/Godot/wxapkg
  capability_deobf      CAPA-lite rules, crypto S-boxes, XOR crib/RC4/zlib/stackstrings, recursive structural diff
  ecosystem_bridges     SARIF 2.1.0, Knowledge Graph triples, retained views, evidence_format=2 bundles
  triage                entropy, polyglots, redacted IOCs, optional YARA, auto-routing & HTML briefs
"""

from __future__ import annotations

from . import (
    artifact_clustering,
    binary_forensics,
    bundle_audit,
    capability_deobf,
    data_debug_forensics,
    directory_identity,
    ecosystem_bridges,
    envelope,
    firmware_carve,
    firmware_forensics,
    forensic_logs,
    html_brief,
    io_guard,
    model_audit,
    native_deep,
    package_audit,
    release_diff,
    rol_v2,
    structural_diff,
    triage,
)
from .io_guard import BudgetExceededError, Budgets, TargetFailure, enforce_integer_text_budget, guarded

__all__ = [
    "BudgetExceededError",
    "Budgets",
    "TargetFailure",
    "artifact_clustering",
    "binary_forensics",
    "bundle_audit",
    "capability_deobf",
    "data_debug_forensics",
    "directory_identity",
    "ecosystem_bridges",
    "enforce_integer_text_budget",
    "envelope",
    "firmware_carve",
    "firmware_forensics",
    "forensic_logs",
    "guarded",
    "html_brief",
    "io_guard",
    "model_audit",
    "native_deep",
    "package_audit",
    "release_diff",
    "rol_v2",
    "structural_diff",
    "triage",
]
