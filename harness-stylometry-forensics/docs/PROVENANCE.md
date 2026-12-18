# Provenance & Lineage: `harness-stylometry-forensics`

Links: [README](../README.md) | [Operational Contract](../CONTEXT.md)

## Source Lineage

Ported and hardened to pure Python stdlib from `SME (Lawnmower Man v3.0.1)`:
- `src/scribe/engine.py`, `pystyl_wrapper.py`, `rolling_delta.py`, `impostors_checker.py`, `contrastive_analyzer.py` → `_tools/stylo_core/fingerprint.py`, `stylometry.py` (with dummy placeholders replaced by real corpus inputs)
- `extensions/ext_stetho_scan/statistical_watermark_decoder.py` → `_tools/stylo_core/watermarks.py`
- `src/core/gatekeeper_logic.py`, `extensions/ext_synthetic_source_auditor/sda_engine.py` → `_tools/stylo_core/veracity.py`
- `extensions/ext_behavior_audit/rhetorical_behavior_audit.py`, `src/analysis/rhetoric.py`, `extensions/ext_logic_auditor/plugin.py` → `_tools/stylo_core/rhetoric_logic.py`

## SHA-256 Content-Digest Provenance

- Every analyzer emits a `stylo_core.envelope/1` sealed with `ev:<sha256>`.
- Pipelines pack envelopes into a `stylo_core.bundle/2` sealed with `stylob:<sha256>`.
- Exported `stylo_core.kg_triples/1` triples carry `provenance: ev:<sha256>` and explicit `inferred` flags (`true` for probabilistic attribution/NTS, `false` for deterministic counts/markers).
