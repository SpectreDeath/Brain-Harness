# Stage 02 Draft — ROL v2 Closure, Release-Tree Diff & Differential Facet Verification

- **Ingested ROL Evidence IDs:**
  - WASM: `ev:ea1e2fabdebe5f1bcf49cf58af3a7db114801266d99fa08ac6deffc4a1b0dd4e` (`wasm_sections`, `wasm_exports`)
  - ELF: `ev:e23c95b01a5200ead3c8d0bb570f6fcb09a615313f031fe01245665f30b3cb78` (`hardening`, `elf_dynamic`, `elf_notes`, `kernel_module`, `sbom`)
- **Obligation:** `ob_wasm_0001` (`unowned -> characterized -> implemented -> verified`) -> `fixtures/reconstructed_add.py` (SHA-256 `e2fb6c2963a37d3afe98c191edc7da84ed1b9dfd0ec349aa1694f587c733edc2`)
- **Closure & ROL v2 Applicability:** `closure_digest=83565c066a07ad0ad664320a6be37a6181090db87ef8dcf69a912dce7afabb00` (`is_closed=true`, `v2_closed=true`, `owner_drifts=[]`, `dangling_evidence_ids=[]`)
- **Provider Differential Report:** `rep:7ac02260ee4c3b36bfd7d3473af7cc77bc7b2a71b08f59919ec721d672973059` (`overall_status=unknown`, `identity=unchanged`, `calls=unchanged`, `assembly=changed`, `pseudocode=unknown`, `cfg=unknown`)
- **Directory Identity Diff (`rea-directory-tree` v1):** `rep:f1fb29297dda0ed452c61ca0e53bcbecadc2f2a82c9032ceca2422dc2e24777f` (`overall_status=changed`, `added=[CHANGELOG.txt]`, `modified=[manifest.json]`)
- **Absence Gate Check:** `cov_complete.json` -> `absence_claimable=true`; `cov_truncated.json` -> `absence_claimable=false`
