# Real-data loop gaps plan — 2026-12-17 EST

## Why

The investigative loop recipe (hub_ontology_stylo_osint_re_loop) was run
against real evidence (a real document corpus + a real OSInt case) instead
of the Acme fixtures. Mechanical verdict: clean — 14 steps, 18 typed
edges, receipt verified, ~4s, zero code changes; kinetic gate routed to
REQUIRE_HUMAN_APPROVAL on interval width alone; a genuine shared-domain
pivot was found. Analytical verdict: the loop processes evidence without
understanding it. Four gaps, in dependency order. Each is done when the
same real-data run shows a number move.

## 1. Case-record entity ingestion (harness-osint)

Case-record entities (external IDs, confidence values) currently emit zero
indicators and no triples, and no case node exists in the fused graph.
The corroborated layer — the actual findings of a case — never enters
the graph, so fusion, bridging, and reasoning operate without it.

- Emit indicators/triples for case-record entities, carrying confidence
  as a subjective-logic opinion, not a point score.
- Emit a stable case node (case:<CASE-ID>) linked to its entities,
  captures, and hypotheses.
- Done when: fused graph contains case entities + case node on re-run.

## 2. Alias resolution beyond prefixes (harness-ontology-spider bridge)

Bridge-aliases merges actor:/person: prefixes only. Name variants
(short/long forms of the same person) and polluted header strings become
distinct entities through the whole graph; cross-harness corroboration
counted 0 despite four harnesses describing the same subject.

- Normalize entity labels before node creation (strip header/annotation
  pollution).
- Resolve name variants via alias table + token containment, emitting
  same-as triples with opinions rather than silent merges.
- Done when: one node per real subject; corroborated_count > 0.
- Depends on 1: no point resolving aliases for entities that never arrive.

## 3. Per-document stylometry in-chain (harness-stylometry-forensics)

ingest-records concatenates all documents into one text: no authorship
comparison happens in-chain, the summary is empty, and rhetoric
"contradictions" are cross-document artifacts.

- Keep documents separate through ingest; run candidate comparison
  (known-author set vs questioned document) inside the recipe.
- Emit authorship triples with opinions (impostors confidence as
  interval), watermark markers per document.
- Done when: in-chain result reproduces the standalone hold-out finding
  and cross-document contradictions disappear.

## 4. Corroboration counting + source independence (harness-knowledge-graph)

Fusion does not count independent cross-harness corroboration, and source
independence scored 9/9 "low risk" for same-author documents plus a
derived dossier.

- Same entity asserted by independent harnesses increments corroboration
  and fuses opinions (cumulative fusion), visibly.
- Independence model must discount same-author and derived sources.
- Done when: corroboration count and independence score are honest
  numbers on re-run.

## Verification

Re-run the real-data loop after each fix; then a second case with a
different shape (no writing corpus) to check the fixes generalize.
Fixture recipes must stay green throughout (root suite + audit-recipes).

## Smaller tails

- Captures must be copied inside the manifest dir (unsafe_path): an
  external canonical case store cannot be ingested in place, so every
  run forks evidence. Allow declared external capture roots, read-only.
- Demo case IDs leak into real runs (e.g. STYLO-DEMO-001).
- ont_query with a nonexistent start node returns reachable=0 silently;
  node naming differs per harness (case:<hash> vs dataset:<ID>).
- ACH keyword capture scores a corroborated identity weakly; hypothesis
  evidence should incorporate case-record entities once gap 1 lands.
- Data-viz on text records is near-vacuous (word/char correlation);
  route viz only where tabular signal exists, or label it honestly.
