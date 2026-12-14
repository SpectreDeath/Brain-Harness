# CLI Reference — `doc_cli.py`

Entrypoint: `.agents/skills/developer-docs-architect/scripts/doc_cli.py`

## Subcommands

- `run-pipeline <manifest> [--detail auto|summary|complete] [-o FILE]` — execute AST doc sync, Diataxis lint, diagram topology validation, and pack `doc_core.bundle/2`.
- `ast-sync --py FILE --doc FILE` — compare Python public AST symbols against Markdown reference docs (includes priority- & evidence-ranked `ranked_findings`).
- `lint-diataxis <docs_dir> [--openapi FILE]` — audit Diataxis quadrants, headings, relative links/anchors, and OpenAPI routes.
- `link-refs <md_file> --refs <refs_json>` — inject unambiguous PR/arXiv/card Markdown links while preserving code fences and existing links.
- `validate-diagram <diagram_spec>` — verify cluster/node/edge integrity and DAG layering, emitting Mermaid output.
- `inspect-bundle <bundle_file>` — verify `doc_core.bundle/2` and nested `ev:<sha256>` checksums.
- `kg-export <bundle_file>` — emit `doc_core.kg_triples/1` triples for downstream KG fusion.

## Library Seam Additions

- `_tools/doc_core` also exposes `build_llms_bundle` (`llms.txt` + byte-budgeted `llms-full.txt` chunks with comment stripping & delimiter escaping) and `ranked_drift_findings` (severity/evidence-sorted AST drift findings without truncation caps).
