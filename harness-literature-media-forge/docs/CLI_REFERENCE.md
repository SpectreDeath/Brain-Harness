# CLI Reference — `lit_cli.py`

Entrypoint: `.agents/skills/book-to-skill-forge/scripts/lit_cli.py`

## Subcommands

- `run-pipeline <manifest> [--detail auto|summary|complete] [-o FILE]` — run dual-lens distillation, VTT transcript isnad verification, TF-IDF linking, and pack `lit_core.bundle/2`.
- `dual-lens <chapter_file> [--skill-name NAME]` — distill markdown chapter into `SKILL.md` + `CARD.md` drafts.
- `verify-vault <transcript_file> --claims-json FILE` — verify verbatim quote chains against VTT/SRT cues.
- `tfidf-links <docs_json> [--threshold 0.15]` — compute cross-document TF-IDF cosine links.
- `inspect-bundle <bundle_file>` — verify `lit_core.bundle/2` and nested `ev:<sha256>` checksums.
- `kg-export <bundle_file>` — emit `lit_core.kg_triples/1` triples for downstream KG fusion.
- `extract-html <html_file> [--max-bytes N] [--max-tags N] [--max-text-chars N] [-o FILE]` — offline streaming bounded HTML extraction via stdlib `html.parser` (no script execution, missing fields `unknown`, `absence_claimable=false`, flags hidden/`display:none` text and wraps `clean_text` in a sealed `compose_core.untrusted_output_envelope/1`).
- `webxtract-pipeline <manifest> [--detail auto|summary|complete] [-o FILE]` — run offline streaming HTML extraction over manifest pages, pack `lit_core.bundle/2`, and emit `lit_core.kg_triples/1` (including shield verdict, quarantine state, and hidden-text metadata).

## Declared Limitations (`webxtract` & Untrusted-Output Envelope)

- The untrusted-output envelope scanner is a deterministic pattern/encoding classifier, not a security sandbox or guarantee against novel/semantic prompt injections (`absence_claimable=false`).
- `uenv:`/`ushield:`/`ev:`/`litb:`/`compb:` checksums are unkeyed SHA-256 tamper-evident digests, not keyed signatures.
- Static HTML parsing flags `hidden`/`aria-hidden="true"`/`display:none`/`visibility:hidden`/`opacity:0`/`font-size:0` text that lands in extracted content; client-side JS-rendered DOM injections remain out of scope.
