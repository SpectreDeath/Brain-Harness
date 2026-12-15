# Factory Voice & Domain Guidelines: `harness-stylometry-forensics`

- **Domain:** `linguistic_and_stylometric_forensics` (`record_library`)
- **Mission:** Execute pure-stdlib linguistic fingerprinting, probabilistic authorship attribution, watermark decoding, epistemic veracity scoring, and rhetorical contradiction audits tracked as tamper-evident `stylo_core` bundles.

## Bundled Capabilities
- `icm-workspace-architect`
- `stylometric-authorship-forensics`
- `synthetic-watermark-veracity`
- `rhetorical-contradiction-audit`

## Hard Boundaries
- Do NOT perform: Binary disassembly, YARA scans, or active OSINT network reconnaissance.
- Do NOT claim definitive authorship from probabilistic stylometry or short text samples (`<150` tokens).
- Stay within `<8,000` tokens per active step and emit deterministic JSON artifacts only.
