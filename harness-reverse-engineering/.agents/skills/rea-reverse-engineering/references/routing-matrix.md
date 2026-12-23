# Deterministic Artifact-Type Routing Matrix

The REA toolkit routes inspection targets across 14 artifact categories based on deterministic magic bytes, file container structures, and header fields:

> **Scope note:** The table below documents historical upstream target routing concepts. In this standalone branch harness, **no native disassembler, decompiler, Ghidra/JADX bridge, or `plugin.rea_*` runtime is bundled**. Only the pure-stdlib `_tools/re_core/` adapters in the second table execute here.

| Artifact Kind | Detection Rule | Historical Upstream Route (Not Bundled) | Notes |
|---|---|---|---|
| **ELF** | Magic `\x7fELF` at offset 0 | `plugin.rea_native` | Use `scripts/binary_forensics.py` for headers/symbols/relocations/hardening |
| **PE Managed** | `MZ` at 0, `PE\0\0`, and Optional Header Data Directory #14 (CLR RVA) > 0 | `plugin.rea_managed_runtime` | Use `scripts/binary_forensics.py` for PE headers/imports/exports |
| **PE Native** | `MZ` at 0, `PE\0\0`, and CLR RVA == 0 | `plugin.rea_native` | Use `scripts/binary_forensics.py` for PE headers/imports/exports |
| **DOS MZ** | `MZ` at 0 without valid `PE\0\0` signature | `plugin.rea_native` | Not disassembled here |
| **APK** | ZIP archive (`PK\x03\x04`) containing `AndroidManifest.xml` or `.apk` suffix | `plugin.rea_mobile_firmware` | Use `scripts/package_release_audit.py` for ZIP/signature metadata (no JADX decompilation) |
| **ASAR** | Chromium pickle header with `{"files": ...}` or `.asar` suffix | `plugin.rea_javascript` | `electron_inspect` (IPC channels, manifest) |
| **WASM** | Magic `\x00asm\x01\x00\x00\x00` at offset 0 or `.wasm` suffix | `plugin.rea_native` | Use `scripts/binary_forensics.py wasm` for sections/imports/exports |
| **IL2CPP Metadata** | Magic `\xaf\x1b\xb1\xfa` (0xFAB11BAF) or `global-metadata.dat` | `plugin.rea_managed_runtime` | Use `scripts/bundle_model_audit.py standalone` |
| **AI Model Weights** | Magic `GGUF` at offset 0 (`.gguf`) or 8-byte uint64 JSON header size (`.safetensors`) | `plugin.rea_managed_runtime` | Use `scripts/bundle_model_audit.py model` |
| **CPython Bytecode** | Magic tag `\r\n` at offsets 2-4 or `.pyc` suffix | `plugin.rea_managed_runtime` | Header/version detection only (no Python opcode disassembly in `_tools/re_core`) |
| **HAR Capture** | JSON root with `log.version` and `log.entries` or `.har` suffix | `plugin.rea_javascript` | `har_inspect` (passive offline requests/responses) |
| **JavaScript Bundle** | Minified script heuristics or `.js`/`.mjs`/`.cjs` suffix | `plugin.rea_javascript` | `recover_sources` (Wakaru ^1.13.0 deobfuscation) |
| **EVM Bytecode** | `0x`-prefixed or raw hex string matching EVM opcodes | `plugin.rea_native` | `evm_interface` (4-byte selectors, ABI resolution) |
| **Firmware Blob** | Magic `hsqs`/`sqsh` or `.bin`/`.fw` suffix | `plugin.rea_mobile_firmware` | `firmware_inspect_regions` (Binwalk / Unblob) |

## Pure-Static REA v7.0 Forensics & Package Adapters (`_tools/re_core/`)

| Target | Detection / Magic | Co-Located Script | Primary Facets |
|---|---|---|---|
| **ELF / PE / Mach-O / WASM / EVM** | `\x7fELF`, `MZ`+`PE\0\0`, Mach-O thin/FAT, `\x00asm`, EVM raw/`0x` hex, Go/Rust SBOM | `scripts/binary_forensics.py` | `hardening`, `pe_imports`, `pe_certificates`, `elf_dynamic`, `elf_notes`, `kernel_module`, `wasm_module`, `wasm_imports`, `wasm_exports`, `evm_bytecode`, `evm_selectors`, `evm_security`, `sbom` |
| **OCI / VSIX / NuGet / deb / ar / SWF / ISO / HarmonyOS** | `oci-layout`+`index.json`, `.vsix`, `.nupkg`, `!<arch>\n`, `FWS`/`CWS`/`ZWS`, `CD001` ISO 9660, `.hap`/`.hsp`/`.app` | `scripts/package_release_audit.py` | `oci_layout`, `vsix_package`, `nuget_package`, `ar_archive`, `deb_control`, `deb_data`, `swf_container`, `iso9660_container`, `harmony_package`, `harmony_native` |
| **PyInstaller / `.lnk` / Flutter APK** | `MEI\x0c\x0b\x0a\x0b\x0e`, `0x4C`+MS-SHLLINK CLSID, `APK Sig Block 42` | `scripts/package_release_audit.py` | `pyinstaller_carchive`, `windows_shortcut`, `apk_signatures`, `flutter_app` |
| **Release Directory & Exposure** | Directory tree (`rea-directory-tree` v1) or archive | `scripts/package_release_audit.py` | `dir-digest`, `diff-dirs`, `release_exposure` (secret-scrubbed) |
| **Devicetree, UEFI NVRAM & Image4** | FDT `0xd00dfeed`, DTBO `0xd7b7ab1e`, ASN.1 `IMG4`/`IM4P`/`IM4M`, EDK2/AMI NVRAM | `scripts/firmware_forensics.py` | `fdt_header`, `derived` (chosen/aliases/phandles), `image4_container`, `payload`, `restore_info`, `uefi_nvram_store`, `uefi_nvram_variables` |
| **Vector Tables & Firmware Images** | Cortex-M / RISC-V `mtvec`/CLIC + optional SVD, `_FVH`, UF2, `:ihex`, `S[0-9]` | `scripts/firmware_forensics.py` | `vectors`, `shared_handlers`, `anomalies`, `uefi_fv_header`, `uf2_summary`, `ihex_summary`, `srec_summary` |
| **DWARF & Erlang BEAM** | `.debug_*`/`.zdebug_*`/`__DWARF`, `FOR1...BEAM` (pre-OTP28 & OTP28+) | `scripts/data_debug_forensics.py` | `dwarf_units`, `beam_summary`, `atoms`, `exports`, `imports`, `lambdas` |
| **SQLite / IPS / API-HAR / Captures / Assets** | `SQLite format 3`, `.ips`, OpenAPI/GraphQL+`.har`/`.saz`, Playwright/qlog, DDS/GLB/KTX/OggOpus/VkCache | `scripts/data_debug_forensics.py` | `schema_objects` (`immutable=1`), `ips_header`, `api_diff`, `web_capture`, `capture_records`, `asset_header` |
| **Unified Triage, Views & Bundles** | Any file or directory (`electron_asar`, `godot_pck`, `pyinstaller`, etc.) | `scripts/re_triage.py` | `entropy`, `polyglots`, `strings_iocs`, `yara_matches`, `routed_inspector`, `sarif-export`, `kg-export`, `view`, `bundle-pack`, `bundle-inspect` |
| **Native Unwind / Rich / Core / Drivers** | `.eh_frame`, `.pdata`, `LC_FUNCTION_STARTS`, `Rich`, `LoadConfig`, `ET_CORE`, `.ko`/`.sys` | `scripts/binary_forensics.py` | `unwind_ranges`, `pe_rich_header`, `pe_load_config`, `native_initializers`, `elf_core_dump`, `kernel_driver_deep`, `function_matching` |
| **AI Models, Pickle AST & Bundles** | `GGUF`, `.safetensors`, `.pkl`/`.pt` ZIP, Electron fuses, `.NET`/Node SEA/Deno/Bun, `GDPC`, `UnityFS`, `IL2CPP`, `wxapkg` | `scripts/bundle_model_audit.py` | `model_header`, `model_tensors`, `pickle_findings`, `electron_fuses`, `standalone_bundle`, `godot_pck`, `il2cpp_metadata` |
| **Flash Carve, UBI, Boot & GPU Shaders** | `SquashFS`/entropy carve, `UBI#`, `ANDROID!`, `AVB0`, `0xed26ff3a`, `0x67446c61` `super`, `CrAU`, `uImage`/`FIT`, `MCUboot`, `ESP32`/`ESP-IDF NVS`, `bFLT`, `SPIR-V`, `DXBC`/`MTLB` | `scripts/firmware_forensics.py` | `carved_regions`, `ubi_image`, `ubi_volumes`, `android_boot`, `android_vbmeta`, `android_sparse`, `android_super`, `uimage`, `fit_images`, `mcuboot_header`, `esp_nvs_entries`, `gpu_shader` |
| **Firmware Arch & Load-Base Candidates** | Headerless firmware/flash dumps (`arch-candidates`, uImage/ELF/ESP/Cortex-M/instruction census) | `scripts/firmware_forensics.py` | `arch_candidates`, `instruction_census`, `detectors` |
| **EVTX, PCAP/PCAPNG, NTFS & Audit Logs** | `ElfFile\x00`, `pcap`/`pcapng` (`DNS`/`TLS SNI/JA3`), `$MFT`/`$UsnJrnl`, K8s Audit/systemd/`auditd`/`utmp` | `scripts/data_debug_forensics.py` | `evtx_events`, `tls_client_hellos`, `dns_queries`, `ntfs_mft_records`, `audit_log_summary`, `audit_events` |
| **Capabilities, Deobf & Struct Diff** | Imports/sections/crypto S-boxes, XOR cribs/RC4/stackstrings, Diffoscope facet diff | `scripts/deobf_capa_audit.py` | `capabilities`, `crypto_constants`, `xor_crib_hits`, `stackstrings_heuristic`, `structural_diff` |

