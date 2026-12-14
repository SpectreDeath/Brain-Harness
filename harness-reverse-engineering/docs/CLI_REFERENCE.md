# CLI Reference: `harness-reverse-engineering`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

All reverse-engineering skill CLIs live under `.agents/skills/<skill>/scripts/`, delegate domain logic to the pure Python 3.11+ stdlib `_tools/re_core/` seam, operate **strictly passively offline**, sanitize machine-local paths (`sanitize_path`), and emit canonical `re_core.envelope/1` JSON or structured `TargetFailure` / `BudgetExceededError` errors.

---

## 1. Unified Triage Gateway & Ecosystem Bridges (`re_triage.py`)

Location: [re_triage.py](../.agents/skills/rea-reverse-engineering/scripts/re_triage.py)

| Command | Arguments / Key Options | Behavior |
|---|---|---|
| `triage` | `TARGET` (`--html PATH`, `--rules PATH`, `--detail auto\|summary\|complete`, `--budget-bytes INT`, `-o/--output PATH`) | Auto-routes files (ELF/PE/Mach-O/WASM, firmware/UBI/UEFI-NVRAM/MCUboot/Android-super, DWARF, BEAM, SQLite, IPS, SAZ/Playwright/qlog captures, GGUF/safetensors, pickle/PyTorch `.pt`, Godot/UnityFS/IL2CPP/wxapkg/XAR/V8/SWF, boot/flash/ESP-NVS/GPU shaders, EVTX/PCAP/NTFS/K8s/systemd/auditd/utmp, ISO9660/HarmonyOS `.hap`/`.hsp`/`.app`/ZIP/DEB/RPM/CI/packages) or directories (`rea-directory-tree` v1, release exposure, Electron ASAR & unpacked `resources/app`, Godot, PyInstaller, Tauri) into one unified envelope + optional XSS-safe dark-mode HTML/Mermaid brief and `--detail auto\|summary` delivery budgeting. |
| `entropy` | `TARGET` (`--window-size INT=256`, `-o/--output`) | Overall & windowed Shannon entropy, packing heuristics (`UPX!`, `ASPack`, `MPRESS`, `PyInstaller`), and embedded polyglot magic offsets. |
| `strings` | `TARGET` (`--min-len INT=4`, `-o/--output`) | Bounded ASCII + UTF-16LE strings, URL/IPv4/domain classification, and secret-scrubbed exposure hits (`_EXPOSURE_RULES`). |
| `yara` | `TARGET` (`--rules PATH`, `-o/--output`) | Optional passive `yara` matcher; emits an explicit unavailable facet with reason when `yara-python` is not installed. |
| `sarif-export` | `EVIDENCE_JSON` (`-o/--output`) | Projects exposure, unsafe pickle AST, CAPA capabilities, and enabled Electron fuses from an envelope or `evidence_format=2` bundle into **SARIF 2.1.0**. |
| `kg-export` | `EVIDENCE_JSON` (`-o/--output`) | Emits `(subject, predicate, object, provenance)` Knowledge Graph triples from an envelope or `evidence_format=2` bundle across URLs, IPs, ATT&CK capabilities, imports, and SBOM packages. |
| `view` | `EVIDENCE_JSON` (`--collection STR`, `--offset INT=0`, `--limit INT=64`, `--fields CSV`, `--max-response-bytes INT`, `-o/--output`) | Deterministic offline projection/paging (with `page.next_offset` and optional byte-budget auto-shrinking) over a saved canonical envelope without reopening the target file. |
| `bundle-pack` | `EVIDENCE_FILES...` (`--note STR`, `-o/--output`) | Verifies each canonical envelope's `evidence_id` and packs multiple envelopes into a tamper-evident `evidence_format=2` bundle with deterministic `bundle_id`. |
| `bundle-inspect` | `BUNDLE_JSON` (`--filter-kind STR`, `--filter-sha256 STR`, `--evidence-id STR`, `--detail auto\|summary\|complete`, `--budget-bytes INT`, `-o/--output`) | Verifies `bundle_id` + per-entry `evidence_id` integrity and filters/projects packed bundles under delivery budgets. |

---

## 2. Static Binary & Native Deep Forensics (`binary_forensics.py`)

Location: [binary_forensics.py](../.agents/skills/rea-reverse-engineering/scripts/binary_forensics.py)

| Command | Arguments / Key Options | Behavior |
|---|---|---|
| `inspect` | `TARGET` (`--max-bytes`, `--max-records`, `--sanitize-paths`, `-o/--output`) | Combined mitigation hardening, PE imports/imphash/certs/overlay, ELF dynamic/notes/`.ko`, and Go/Rust SBOM. |
| `hardening` | `TARGET` | ELF PIE/NX/RELRO/canary/CET/BTI/PAC, PE ASLR/DEP/CFG/SEH/Authenticode, Mach-O thin/FAT PIE/NX/`cryptid`. |
| `pe-imports` | `TARGET` | Bounded PE import & delay-load tables + `pefile`-compatible `imphash`. |
| `pe-certs` | `TARGET` | `WIN_CERTIFICATE` Authenticode directory entries & post-section overlay SHA-256 (checksums reported without execution/trust claim). |
| `elf-info` | `TARGET` | `DT_NEEDED`, `SONAME`, `RPATH`/`RUNPATH`, `PT_NOTE` (GNU Build-ID), `.ko` `.modinfo`/`__versions`/module signature trailer. |
| `sbom` | `TARGET` (`--format json\|cyclonedx`) | Go `\xff Go buildinf:` dependencies and Rust `cargo-auditable` `.dep-v0` JSON / **CycloneDX 1.5**. |
| `unwind` | `TARGET` | Stripped function boundaries: ELF `.eh_frame`/`.eh_frame_hdr` + `eh_frame_hdr_agreement`, PE `.pdata`/`UNWIND_INFO`, Mach-O `LC_FUNCTION_STARTS`. |
| `rich-header` | `TARGET` | Decodes PE `DanS`/`Rich` XOR entries (`prod_id`, `build_id`, `object_count`) and verifies MS DOS-stub checksum. |
| `load-config` | `TARGET` | PE `IMAGE_LOAD_CONFIG_DIRECTORY` (`GuardFlags`, `SecurityCookie`, GuardCF table, SEH table). |
| `initializers` | `TARGET` | ELF `.preinit_array`/`.init_array`/`.fini_array`, PE TLS callbacks + `.CRT$XC*`/`.CRT$XT*`, Mach-O `__mod_init_func`/`__mod_term_func`. |
| `core-dump` | `TARGET` | Linux ELF `ET_CORE` `PT_NOTE` parser (`NT_PRSTATUS` signal classification, sanitized `NT_FILE` & `NT_PRPSINFO`, `NT_AUXV`). |
| `driver-info` | `TARGET` | Deep `.ko` (`__ksymtab_gpl` vs `__ksymtab`, hardware aliases) and Windows `.sys` (WDM/KMDF/WDF/NDIS/Minifilter) analysis. |
| `match-functions` | `LEFT_TARGET RIGHT_TARGET` | Compares stripped unwind/function starts & prologue SHA-256 fingerprints across two builds. |
| `wasm` | `TARGET` | Passively parses WebAssembly sections (IDs 0–12), custom metadata (DWARF/`name`/`producers`/`.dep-v0`), imports, exports, memories, and SBOM. |
| `evm` | `TARGET` | Scans raw or ASCII hex EVM bytecode skipping `PUSH` immediates for `PUSH4` candidate dispatcher selectors (`inferred: true`), security opcodes (`DELEGATECALL`/`SELFDESTRUCT`/`SSTORE`/`CREATE2`), and Solidity/Vyper CBOR metadata. |
| `uniffi-inspect` | `TARGET` | Recovers UniFFI FFI namespaces, contract-version/checksum symbols, and `uniffi_meta` records passively from ELF/PE/Mach-O binaries. |

---

## 3. Package, Container & Release-Tree Auditing (`package_release_audit.py`)

Location: [package_release_audit.py](../.agents/skills/rea-reverse-engineering/scripts/package_release_audit.py)

| Command | Behavior |
|---|---|
| `inspect TARGET` | Zip-Slip-safe passive inspection of OCI layouts (digest verification), `.vsix`, `.nupkg`, `.deb`/Unix `ar` (GNU/BSD/Microsoft), ISO 9660 (`CD001` / Joliet), HarmonyOS Stage/FA `.hap`/`.hsp`/`.app` App Packs, Flash `.swf` (`FWS`/`CWS`/`ZWS`), PyInstaller CArchive trailers, Windows `.lnk`, APK v2/v3 signatures & Flutter bundles, RPM/TAR/CPython `.pyc`/JVM `.class`/`.asar` (with XXE `<!DOCTYPE`/`<!ENTITY>` rejection). |
| `dir-digest DIR` | Computes deterministic `rea-directory-tree` v1 canonical SHA-256 (non-following symlink target hashing, partial-walk digest suppression). |
| `diff-dirs LEFT RIGHT` | Emits a 3-valued `DifferentialReport` comparing `added`, `removed`, `modified`, and `kind_changed` entries. |
| `audit-exposure TARGET` | Scans directories, ZIPs, TARs, or files for `.map`, `.env*`, `.git/`, private keys, and tokens with automatic secret redaction. |
| `cluster-artifacts TARGETS...` | Partitions multiple directories or retained Evidence JSONs by `root-sha256` into paged families while isolating incomplete/scope-mismatched inventories into `unplaced_members`. |

---

## 4. Firmware, Flash Carving & GPU Shaders (`firmware_forensics.py`)

Location: [firmware_forensics.py](../.agents/skills/rea-reverse-engineering/scripts/firmware_forensics.py)

| Command | Behavior |
|---|---|
| `image TARGET` | Auto-detects Devicetree FDT/DTBO, Apple Image4 (`IMG4`/`IM4P`/`IM4M`/`IM4R`), UEFI `_FVH` + FFS entries, Microsoft UF2, Intel HEX (checksum verified), and Motorola S-Record. |
| `dtb TARGET` | Parses FDT `0xd00dfeed` (v16/v17) & Android DTBO `0xd7b7ab1e`, `mem_rsvmap`, `/chosen`, `/aliases`, phandle targets, and DTSpec §5.4.1 nonzero padding. |
| `vectors TARGET --arch ARCH` | Decodes ARM Cortex-M (`armv6-m`..`armv8.1-m.main`) and RISC-V (`rv32/64-mtvec`, `rv32/64-clic`) vector tables, checks Thumb bits/reserved slots/VTOR alignment/shared handlers, and optionally binds XXE-safe `--svd` IRQs. |
| `image4 TARGET` | Enforces Image4 DER depth/element/property ceilings, detects `bvx*`/`complzss`/encrypted keybag presence, and redacts keybag & `IM4R` values. |
| `carve TARGET` | Binwalk-style sliding-window entropy changepoints (`--window-size`) + embedded magic carver (`SquashFS`, `CramFS`, `XZ`, `Zstd`, `gzip`, `uImage`, `FIT`, `TRX`). |
| `boot TARGET` | Android Boot Image (`ANDROID!`), AVB `vbmeta` (`AVB0`), Android Sparse (`0xed26ff3a`), Android `super` dynamic partitions (`0x67446c61`), OTA `CrAU`, U-Boot `uImage` (CRC32 verified), FIT, MCUboot (`0x96f3b83d` v2 header/TLV/digest), ESP32 (`0xE9`) & ESP-IDF NVS partitions, Qualcomm MBN, and uClinux `bFLT`. |
| `arch-candidates TARGET` | Heuristic CPU architecture, endianness, and Cortex-M load-base candidate scanner (`--max-scan-bytes`) combining uImage, embedded ELF, ESP header, Cortex-M vector table, and 9-profile instruction signature census. |
| `fit TARGET` | U-Boot FIT `/images/*` and `/configurations/*` node summary layered on the FDT parser. |
| `ubi TARGET` | Scans UBI flash images (`UBI#` EC/VID headers, UBI CRC-32, PEB grid, `vtbl` `0x7FFFEFFF`, `sqnum` resolution, in-memory volume SHA-256). |
| `romfs TARGET` | Passively parses Linux `-rom1fs-` filesystem superblocks, big-endian word checksums, directory trees, file SHA-256 digests, and passive symlink/hardlink targets without extraction. |
| `nvram TARGET` | Parses EDK2 UEFI NVRAM Variable Store headers (`plain`/`authenticated` variable GUIDs/attributes, state flags) and nested AMI `NVAR` entries. |
| `gpu-shader TARGET` | Header-only inspection for SPIR-V (`0x07230203`), DirectX `DXBC`/`DXIL`, Apple Metal (`MTLB`), and CUDA/AMDGPU ELF code objects. |

---

## 5. Debug Info, Bytecode, DBs, Crashes, APIs, Assets & Logs (`data_debug_forensics.py`)

Location: [data_debug_forensics.py](../.agents/skills/rea-reverse-engineering/scripts/data_debug_forensics.py)

| Command | Behavior |
|---|---|
| `dwarf TARGET` | Extracts DWARF v2–v5 CU headers & root DIEs across ELF (`SHF_COMPRESSED`/`.zdebug_*`/`.gnu_debuglink`), PE, and Mach-O. |
| `beam TARGET` | Parses Erlang/Elixir `FOR1`/`BEAM` chunks (pre-OTP28 & OTP28+ compact atoms, strict `AtU8` UTF-8 check, `ExpT`/`ImpT`/`FunT`/`Code`, partial trailing-byte reporting). |
| `sqlite TARGET` | Opens SQLite 3 strictly read-only (`?mode=ro&immutable=1`) without creating `-wal`/`-shm` files; reports companion WAL presence as a limitation. |
| `ips TARGET` | Parses Apple `.ips` crash JSON (line-1 metadata + body, duplicate-key check, Rosetta detection, UUID normalization, deterministic crash classification). |
| `api-diff SPEC HAR_OR_SAZ` | Compares OpenAPI JSON or GraphQL SDL against offline `.har` or Fiddler `.saz` captures while redacting `Authorization`/`Cookie`/`X-API-Key` headers. |
| `capture TARGET` | Summarizes offline web & QUIC captures: Fiddler `.saz`, Playwright trace ZIPs (`*.trace`/`*.network`), and QUIC `qlog`/`.sqlog` with Zip-Slip & credential redaction. |
| `protobuf-scan TARGET` | Passively recovers embedded `FileDescriptorProto` schemas (raw or gzipped) from native, Go, or Python binaries. |
| `asset TARGET` | Reads header-only metadata from DDS (`DX10`), glTF2 GLB, KTX1/KTX2, Ogg Opus, and Vulkan pipeline caches. |
| `evtx TARGET` | Validates Windows `.evtx` header & chunk CRC32s and pages bounded secret-scrubbed BXml tokens (`--offset`, `--limit`) while keeping `coverage` strictly tied to parse/CRC loss. |
| `pcap TARGET` | Passively summarizes PCAP/PCAPNG flows, DNS queries, scrubbed HTTP requests, and TLS ClientHello SNI + ALPN + JA3 fingerprints. |
| `ntfs TARGET` | Decodes NTFS `$MFT` `FILE` records (USA sector fixup verification, `$SI` vs `$FN` timestomping delta flag, ADS names) and `$UsnJrnl` v2/v3 records. |
| `audit-log TARGET` | Parses Kubernetes Audit JSONL (grouped by `auditID`), systemd journal `LPKSHHRH`, Linux `auditd` (decoding hex `proctitle`), and Unix `utmp`/`wtmp` (`glibc-time32`/`glibc-time64`). |

---

## 6. AI Models, Pickle AST & Standalone/Game Bundles (`bundle_model_audit.py`)

Location: [bundle_model_audit.py](../.agents/skills/rea-reverse-engineering/scripts/bundle_model_audit.py)

| Command | Behavior |
|---|---|
| `model TARGET` | Zero-copy GGUF v2/v3 (`--hash header\|full`, refusing big-endian v2) and safetensors header/tensor offset overlap verification. |
| `pickle-audit TARGET` | Passive stdlib `pickletools.genops` opcode & stack AST scanner across `.pkl` and PyTorch `.pt`/`.pth` ZIPs (flags critical/high callables + Zip-Slip without unpickling). |
| `electron-fuses TARGET` | Scans ELF/PE/thin/FAT Mach-O slices (up to 32 sentinels) for Electron fuse wire states (`disabled`/`enabled`/`removed`) and Linux ELF unknown ASAR enforcement. |
| `standalone TARGET` | Inspects `.NET` single-file, Node SEA, Deno, and Bun standalone executable trailers. |
| `v8-cache` / `macos-pkg` / `il2cpp` / `unityfs` / `godot-pck` / `wxapkg` | Passive header/TOC inspection for V8 `.jsc`, macOS XAR `.pkg`, Unity IL2CPP (`0xFAB11BAF`), `UnityFS`, Godot `GDPC` v1/v2, and WeChat `.wxapkg`. |

---

## 7. Capabilities, Deobfuscation & Recursive Structural Diff (`deobf_capa_audit.py`)

Location: [deobf_capa_audit.py](../.agents/skills/rea-reverse-engineering/scripts/deobf_capa_audit.py)

| Command | Behavior |
|---|---|
| `capabilities TARGET` | CAPA-lite declarative JSON rule pack (`--rules` extensible) mapped to ATT&CK IDs + AES S-Box, ChaCha20/Salsa20, SHA-256, and CRC32 constant detection. |
| `deobf TARGET` | Single/4-byte XOR crib recovery, x86/x64 `MOV byte` stackstring heuristics, and composable bounded `--chain` (`base64,urlsafe_b64,hex,rot13,reverse,xor,rc4,zlib,gzip`) with `--key-hex`. |
| `struct-diff LEFT RIGHT` | Recursive facet-by-facet structural diff (`unchanged`/`changed`/`unknown`) across any two artifacts or directories, with optional `--html` brief. |

---

## 8. Budgets & Structured Error Contract (`io_guard.py`)

Default `Budgets`: `max_bytes = 64 MiB`, `max_records = 10,000`, `max_members = 10,000`, `max_member_bytes = 16 MiB`, `max_integer_text_bytes = 8 MiB`, `max_decompress_bytes = 16 MiB`. Exceeding an allowance emits `BudgetExceededError` with `{parameter, effective_value, control}` (and `required_value` only when the reader measured a declared total).

`TargetFailure.failure_kind` maps deterministically across 10 REA v7.0 error kinds (`retry_class` is the sole retry field):

| `failure_kind` | `code` | `category` | `retry_class` |
|---|---|---|---|
| `selection` | `invalid_request` | `invalid_input` | `change_first` |
| `conflict` | `input_conflict` | `invalid_input` | `change_first` |
| `access` | `access_denied` | `unavailable` | `change_first` |
| `unrecognized` / `unsupported` / `malformed` / `truncated` | `unsupported_target` | `unsupported_target` | `never` |
| `integrity` | `target_integrity_mismatch` | `integrity_mismatch` | `never` |
| `changed` | `artifact_changed` | `integrity_mismatch` | `same_call` |
| `io` | `host_io_failed` | `execution_failure` | `same_call` (if transient) / `never` |
