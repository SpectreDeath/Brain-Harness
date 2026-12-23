# Provenance & Design Lineage (`harness-ui-ux`)

- **Pattern Library Concept:** Inspired by the open-ui interaction pattern documentation model; all pattern metadata and guidance files in this harness are original, standalone implementations with zero external dependencies.
- **Data Integrity:** `patterns/index.json` carries a deterministic `index_sha256` computed over canonical JSON; each markdown guidance file carries a normalized-newline `guidance_sha256`.
- **Evidence Sealing:** Every analytical output (`pattern_library`, `a11y_gate_report`, `design_inventory`) is sealed into an `ev:<sha256>` `uiux_core.envelope/1` envelope and packed into a `uiuxb:<sha256>` `uiux_core.bundle/2`.
- **Note on Checksums:** `ev:<sha256>` and `uiuxb:<sha256>` are unkeyed SHA-256 checksums for tamper-evidence against accidental corruption, not keyed cryptographic signatures.
- **Inventory Provenance:** Declared-root entries record portable `root_id`, relative POSIX path, and `sha256:<hex>` file digest without copying or mutating source files.
