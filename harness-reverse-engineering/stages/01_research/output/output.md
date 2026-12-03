# Stage 01 Research — Passive REA & Binary Forensics

- **Target 1 (WASM):** `fixtures/sample_minimal.wasm` (`36` bytes, SHA-256 `b2ddf5d1ff07621d423ae59d5096dd8c3cc694e9d45839ac93045b3f5b8ac394`, kind `wasm`)
  - Evidence ID: `ev:53ff2f4fd90d8eb0d355774c7d56cddc495481d0d75075c461706736c462d098`
  - Facets: `wasm_sections` (`available`), `wasm_exports` (`available`, export `add`)
  - Output: `stages/01_research/output/rea_inspect.json`
- **Target 2 (ELF64):** `fixtures/sample_minimal.elf` (`960` bytes, SHA-256 `80e4caf30362ae707b312734faf8ea172abd72eab7a8b291eb883e910f0bd06f`, kind `elf`)
  - Evidence ID: `ev:ceb7a66cf2bf62af0d9dbb4a6becbea2c904e7bdd8dacb57974eea628f3764d6`
  - Hardening: `pie=true` (`executable`), `nx=true`, `relro=full`, `stack_canary=true`, `cet_ibt=true`, `cet_shstk=true`
  - Dynamic & Notes: `needed=[libc.so.6, libz.so.1]`, `soname=libdemo.so.1`, `runpath=[/opt/lib]`, `build_id=deadbeefcafebabe`
  - Unobserved / Absent: `kernel_module` -> `unknown` (not `ET_REL`), `sbom` -> `absent` (complete traversal)
  - Output: `stages/01_research/output/elf_forensics.json`
