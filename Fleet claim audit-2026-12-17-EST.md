# Fleet claim-vs-code audit — 2026-12-17

Head: bb55dcbe (spawned-harnesses). Read-only; worktree clean after.
Method: 7 parallel groups, 4 harnesses each; README/CARD/dock/microkernel
claims vs code, dock steps vs descriptions, ports, stdlib imports, tests
run per harness, in-place vs copy, stubs/silent zeros/heuristic-as-measurement.

## Headline

**0 of 28 sound as claimed. 21 claim–code mismatch, 7 minor gaps.**
Core calculators are mostly real code — CARD CLI tables match actual
commands nearly everywhere, fixture pipelines run — but headline claims
systematically outrun the code: capabilities that exist only in unbundled
Prime code, gates that trust self-reported inputs, heuristics presented as
measurements, silent perfect scores on empty input, and "pure-stdlib /
standalone" harnesses that cannot run outside this repo. The portal-hub
pattern (understood the idea, built a different thing, labelled it the
right thing) is fleet-wide, not an exception.

Test suites: 13 of 28 red at this head (mostly the shared skills-smoke
test dying on Prime `harness.*` imports; RE 113/125, context-economizer
5/8, lakehouse 9/11, docs 6/8). Root suite green does not cover these.

## Ranked mismatches by severity

1. **Fabricated evidence** — literature-media-forge bundled engine invents
   a 5-segment transcript for unfetchable sources, hard-codes
   `isnad_confidence=0.92, verified=True`, can commit to vault
   (`media_pipeline_engine.py:242-301`), contradicting CARD "Source-Grounded
   Quotes". Repo-distiller `stage-ki` defaults `isnad_verified=True` —
   VERIFIED with zero quote checking (`distill_cli.py:70`,
   `dual_ki_stage.py:14`). Agent-reliability `eval_report/1` fabricates
   `reward_uplift` (default 0.08, floored positive — regressions report
   uplift), generalization, token overhead, blast radius as constants
   (`pipeline.py:80-84`); empty manifest emits a candidate.
2. **Safety gate that doesn't gate** — runtime-governor sandbox is lexical
   only, no symlink resolution, prefix bug verified live:
   `/workspace2/evil` allowed under `/workspace` root
   (`permission_sandbox.py:44-51`). Claim: "Reject any tool path resolving
   outside authorized workspace roots", "Zero sandbox escape paths".
3. **Assurance math inverted** — skill-factory Wilson gate ignores its own
   CI: `non_overlapping_ci` true when CIs overlap (shipped fixture
   included), `pass_gate` on point estimates (`wilson_assurance.py:42-43`).
   Knowledge-graph independence keyed solely by `source_schema`: same
   author/different schemas = corroborated + confidence boost; different
   authors/same schema = 0. Author/source fields discarded at ingest
   (`triple_ingest.py:49-60`, `graph_fusion.py:103-165`). Provenance
   stripped on export despite CARD "Never strip source provenance"
   (`cypher_etl.py:163-176`, `kg_bundle.py:110-122`); pipeline report lacks
   `kg_triples` key its microkernel extract promises.
4. **Headline capability absent from runnable code** — memory-graph
   bi-temporal/RRF/MMR only in unbundled Prime engine; core is decay +
   MinHash + BM25, docstring claims "RRF hybrid fusion" for plain BM25.
   Swarm: Byzantine tolerance, payoff matrices, parallel worktrees — no
   code at all; scheduler is sequential list validation. Lakehouse
   BigQuery/GARF/paperless import absent `harness.*`, cannot import.
   Docs-architect MDX nowhere; OpenAPI check is substring search.
   Repo-plugin-forge: no scaffold command, no GitHub/git access; 4-axis
   audit is filename-presence scoring; unwired driver fabricates
   dependencies/durations/isolation claims. Repo-distiller GitHub
   inspection absent from CLI. Ontology-spider: no Prolog, no subClassOf,
   "SHACL-AF" is a prefix filter, "PROV-O" is labelled dict edges.
   Portal-hub external DB/S3/GCS/REST are audit-only spec checks, never
   connect (`connectors.py:227-296`); directory sources metadata-only.
   Kernel-plugin-dev fuzzing only in legacy script that executes target
   code in-process and writes in place, against "No Brain Mutation".
   Context-economizer collision detection does not exist; "exact token
   footprints" are `chars//4`; "lossless" crusher elides safety lines
   (verified). Cloud-k8s pipeline audits desired state, not live —
   privileged live fixture reports 0 sandbox findings; YAML parser
   silently mangles block scalars/anchors, never errors.
5. **Not standalone, certified anyway** — nearly every core imports
   repo-root `_compose.contracts` unconditionally; copied out of repo,
   pipelines die `ModuleNotFoundError: _compose` (verified across groups).
   Exceptions genuinely standalone: ml-ops, interface-studio cores.
   CLIs need Click. `audit_docs.py` is byte-identical fleet-wide; its
   purity check is a denylist omitting `_compose`/`click`, so it prints
   DOCS_AUDIT_OK on harnesses that cannot import. It never checks
   CARD↔microkernel ports, CLI tables, dock descriptions, or capability
   claims.
6. **Dock entrypoints weaker than names** — `validate` everywhere asserts
   only AGENTS.md exists (honestly described, substantively empty).
   `icm-audit`/`icm-links`/`icm-verdicts` import Prime
   `harness.services.icm_architect`, unrunnable standalone, yet README
   quick-starts present them as the entry path. `microkernel-check` in
   several harnesses is literally the same audit_docs step as `audit-docs`.
   `triage-fixtures` expected_output is the demo case ID echoing back.
7. **Silent success / perfect scores on empty input** — empty manifest
   `{}` succeeds with demo case ID and empty summaries in most pipelines.
   Docs lint empty dir → `compliant: True`. Security red-team empty suite
   → `containment_rate: 1.0, coverage: complete`. GIS unknown CRS/geometry
   → valid. Interface `{}` spec → valid, CORS `*` → valid, `--detail`
   no-op. KG empty ontology → all Gruber criteria true. Reliability empty
   rollouts → agreement 1.0. Skill linter: no CARD.md → compliant.
   Ontology bad start node → reachable 0, coverage complete.
8. **Heuristics presented as measurements** — stylo provider watermark
   signatures (8-token text, zero markers → "META,
   WATERMARK_SIGNALS_DETECTED"), NTS labels from arbitrary penalties,
   summary surfaces drop the limitation disclosures envelopes carry.
   Self-evolution "drift telemetry" = file-existence booleans,
   maturity 1.0; "Pareto" = weighted score, no frontier; rollback
   "verification" trusts self-declared booleans. Arch-modernizer
   `safe_to_refactor` = any non-empty string; "causal DAG" = import graph
   with relative-import blindness. Security "AST taint" = sink patterns,
   no dataflow; "commit-history" = single diff file. RE
   `binary_disassembly` capability with no disassembly. ML-ops Cox PH /
   Xavier / FLOPs / Arrow claims absent; empty manifest fabricates
   envelopes. Mind-artifact questio "gate required" is optional and
   non-blocking; pipeline excludes the real conversations miner.
9. **Ports are CARD/microkernel-only** — absent from README and dock.yaml
   in essentially all 28 (few lone mentions). Emitted schemas are
   namespaced (`<core>.pipeline_report/1`), never bare port names;
   `requires: json/any` is nominal, inputs are ad-hoc manifest shapes;
   several declared provides have no extract path or no consumer code
   (gis geojson/1 no export command; evo requires eval_report/1, nothing
   consumes it; osint run-case schema ≠ declared pipeline_report/1).
10. **Demo IDs in real paths** — every pipeline defaults case_id to
    `*-DEMO-001` when manifest omits it; placeholder CARD text "Execute
    CLI step." for inspect-bundle/kg-export in several harnesses.

## Per-harness verdicts

| Harness | Tests | Verdict | Sharpest gap |
|---|---|---|---|
| agent-reliability | 14✓ | mismatch | fabricated eval_report constants; empty→candidate |
| arch-modernizer | 6✓ | minor | safe_to_refactor = non-empty string |
| cloud-k8s | 7✓ | mismatch | audits desired not live; YAML silent mangle |
| context-economizer | 5✓3✗ | mismatch | no collision code; chars//4 "exact"; crusher elides safety |
| data-lakehouse | 9✓2✗ | mismatch | BigQuery/GARF unbundled Prime imports |
| data-viz | 5✓ | minor | ports CARD-only; _compose copy-out |
| docs-architect | 6✓2✗ | mismatch | MDX absent; empty dir compliant |
| electronics-lab | 10✓1✗ | minor | bt-char confirm gate behind bleak check |
| geospatial-gis | 6✓1✗ | mismatch | broken legacy scripts; unknown CRS/geometry pass |
| interface-studio | 6✓ | mismatch | --detail no-op; specs pass by default |
| kernel-plugin-dev | 10✓ | mismatch | fuzzing legacy/executing/in-place only |
| knowledge-graph | 10✓ | mismatch | schema-keyed independence; provenance stripped |
| literature-media-forge | 4✓ | mismatch | fabricated transcript, verified=True |
| memory-graph | 5✓1✗ | mismatch | bi-temporal/RRF only in Prime code |
| mind-artifact-miner | 4✓1✗ | mismatch | questio gate optional/non-blocking |
| ml-ops | 7✓ | minor | Cox/Xavier/FLOPs absent; silent defaults |
| ontology-spider | 9✓1✗ | mismatch | no Prolog/subClassOf; SHACL/PROV naming |
| osint | 35✓ | minor | unsafe_path copy-fork; port schema mismatch |
| portal-hub | 13✓ | mismatch | external silos audit-only; directory metadata |
| repo-distiller | 3✓1✗ | mismatch | VERIFIED by default; GitHub flow absent |
| repo-plugin-forge | 3✓1✗ | mismatch | no scaffold/GitHub; fabricated driver metrics |
| reverse-engineering | 113✓12✗ | minor | ROL/facet layer Prime-bound; no disassembly |
| runtime-governor | 7✓1✗ | mismatch | lexical jail, /workspace2 escape verified |
| security-forensics | 7✓1✗ | minor | taint/commit-history naming; empty suite 1.0 |
| self-evolution | 11✓ | mismatch | telemetry=existence; Pareto=weighted score |
| skill-factory | 3✓1✗ | mismatch | Wilson gate ignores CI; linter passes no-CARD |
| stylometry-forensics | 7✓ | mismatch | concat ingest; provider/NTS labels in summary |
| swarm-orchestrator | 4✓1✗ | mismatch | Byzantine/payoff/worktree absent |

Soundest: osint (35 behavioral tests, in-place case manager real),
reverse-engineering (16.9k-line parser core), electronics-lab (37
commands as claimed), ml-ops + interface-studio (genuinely standalone
cores), data-viz, arch-modernizer, security-forensics pipelines.

Note: osint case-entity triples — `_append_case_record_triples` exists and
emits tracks_entity/has_role on direct call at this head; the real-run
0-triple path was not reproduced, may be fixed or path-dependent.

## Patterns across the fleet

1. **Template-generated surface, hand-grown core.** Identical audit_docs,
   identical smoke test, identical dock skeleton, identical CARD shape —
   claims generated from the template's vocabulary (telemetry, Pareto,
   Byzantine, SHACL-AF, taint) whether or not the core implements them.
2. **Prime code counted as harness capability.** Bundled skill scripts
   importing `harness.services.*` are listed as tools/capabilities but
   cannot run in the spawned layout; 13 red suites, mostly this.
3. **Gates that trust inputs.** Self-reported scores/booleans/spec fields
   averaged, weighted, or echoed as verdicts (evo, gov review, reliability
   5-level, interface specs, arch safe_to_refactor, distiller VERIFIED).
4. **Fail-open defaults.** Empty/unknown input → success, compliant,
   valid, 1.0, complete coverage. Absence of evidence raises trust
   (stylo vault, kg confidence defaults, sec containment).
5. **Disclosure dropped at summary surface.** Envelopes often carry honest
   limitations; summaries/headlines — what consumers read — carry the
   label only.
6. **Certification that cannot fail.** audit_docs denylist + existence
   checks certify purity/standalone/docs while pipelines can't import
   standalone and claims go unchecked. The check understood the idea and
   did a different thing, saying it is the right thing — same as the hub.

## Fix order if pursued

1. audit_docs: allowlist purity (surface _compose/click), check
   CARD↔microkernel ports, CLI table vs commands, dock tools exist.
2. Decide Prime-only vs vendor for `harness.*` skill scripts; smoke test
   skips or services bundle — 13 red suites either way resolved honestly.
3. Fail-closed empty/unknown input fleet-wide; demo IDs only under
   explicit fixture/demo flag.
4. Downgrade or implement the absent headline claims (swarm, memory,
   lakehouse, docs MDX, rpf scaffold, ont Prolog/SHACL, portal external).
5. Governor jail fix; skill-factory Wilson gate; KG independence key;
   distiller/lit verified defaults — small, high-trust-value.
6. Ports into README/dock or declare CARD/microkernel canonical.
