# Architecture — `doc_core`

`_tools/doc_core` provides a pure-stdlib documentation architecture seam for `harness-docs-architect` with zero third-party runtime dependencies and zero `harness.*` imports.

## Layering

1. **Guards & Envelopes (`io_guard.py`, `envelope.py`)**: bounded reads (`Budgets`), structured `TargetFailure` exits via `@guarded`, 3-valued facets (`available`/`absent`/`unknown`), and `doc_core.envelope/1` hashing (`ev:<sha256>`).
2. **Domain Analyzers**:
   - `ast_doc_sync.py`: stdlib `ast` public symbol extraction vs Markdown code/heading reference reconciliation, plus priority- & evidence-ranked drift findings (`ranked_drift_findings`, also embedded in `check_ast_doc_sync` without truncation caps).
   - `llms_bundle.py`: `build_llms_bundle`, `strip_doc_comments`, `escape_llms_delimiters`, and `sanitize_llms_summary` for generating comment-stripped, delimiter-escaped `llms.txt` indexes and byte-budgeted `llms-full.txt` chunks.
   - `cross_linker.py`: unambiguous PR/paper/card Markdown cross-reference linking (`link_markdown_references`) preserving code fences and existing links.
   - `diataxis_lint.py`: Diataxis quadrant classification (`tutorial`, `howto`, `reference`, `explanation`), heading hierarchy checks, relative link + anchor resolution, and OpenAPI endpoint coverage.
   - `diagram_topo.py`: declarative cluster/node/edge validation, cycle detection (Kahn layering), and Mermaid export.
3. **Bundles & Pipeline (`doc_bundle.py`, `pipeline.py`)**: tamper-evident `doc_core.bundle/2` (`docb:<sha256>`) packing and `doc_core.kg_triples/1` export.
