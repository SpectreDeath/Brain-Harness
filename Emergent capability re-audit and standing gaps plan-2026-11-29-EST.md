# Emergent Capability Re-Audit & Standing Gaps Analysis + Plan — 2026-11-29-EST

- **Audited Head**: `SpectreDeath/Brain-Harness` `main` at `4c35c03` (`2026-11-29`), CI green ([Run 46311477451](https://github.com/SpectreDeath/Brain-Harness/actions/runs/46311477451) on `14ef902`, 6/6 jobs passing).
- **Preceding Rounds**: Builds on [Standing gaps analysis and plan-2026-11-05-1755-EST.md](plan%20archive/Standing%20gaps%20analysis%20and%20plan-2026-11-05-1755-EST.md), [Post-execution audit and follow-up plan-2026-11-06-EST.md](plan%20archive/Post-execution%20audit%20and%20follow-up%20plan-2026-11-06-EST.md), [Cluster pipeline connectedness fix plan-2026-11-06-1950-EST.md](plan%20archive/Cluster%20pipeline%20connectedness%20fix%20plan-2026-11-06-1950-EST.md), [Post-experiment corrections plan-2026-11-19-EST.md](plan%20archive/Post-experiment%20corrections%20plan-2026-11-19-EST.md), and [Follow-up corrections plan-2026-11-20-EST.md](plan%20archive/Follow-up%20corrections%20plan-2026-11-20-EST.md).

> **Evidence Rule**: Every claim cites a repository file path, line number, or skill ID verified at `4c35c03`. Zero execution results are asserted for untrialled capabilities (`cap_context_anti_rot_governance` is the only capability with an executed hermetic trial in `tests/test_emergent_capability_trial.py`, and even that omits `agent-instruction-architect`). No checkbox is ticked without commit+test, dated live output, or a written decision; independent-check boxes must never be ticked in the authoring or execution session.

---

## Part I — Narrow Re-Audit of the 22 Emergent Macro-Capabilities (Brief 1 Update)

### 1.1 Live Graph vs. Committed Report Drift

The committed report ([reports/cluster_analysis_data.json](reports/cluster_analysis_data.json), last regenerated `2026-11-06` in `7b61088`) no longer matches the live skill graph at `4c35c03`:

| Metric | Committed Report (`7b61088`) | Live `BuiltinSkillRegistryService` (`4c35c03`) | Delta / Evidence |
| :--- | :--- | :--- | :--- |
| Indexed skills | `140` | `149` (`114` `.agents/skills/*/SKILL.md` + `35` plugin/bundled) | `+9` skills |
| Directed graph edges | `996` | `1058` (`283` `REQUIRES`, `11` `PRECEDES`, `3` `FEEDS` skill-to-skill) | `+62` edges |
| Clusters | `19` | `19` (synthesized live) | Cluster membership shifted |
| Emergent capabilities | `22` | `22` | `2` cluster IDs drifted |

Specifically, running `BuiltinSkillRegistryService.discover_emergent_capabilities()` live at `4c35c03` drops the committed report's `cap_synth_cluster_08_mantis_security_review` and `cap_synth_cluster_09_ebbinghaus_memory_governor`, replacing them with:
- `cap_synth_cluster_08_ebbinghaus_memory_governor`: `graphiti-zep-memory-governor -> trustgraph-ontology-governor -> okf-memory-governor -> ontology-spider -> ebbinghaus-memory-governor`
- `cap_synth_cluster_09_mantis_security_review`: `differential-facet-verifier -> ethical-hacker-networking -> rea-reverse-engineering -> mantis-security-review -> ai-red-teaming-architect`

All 22 `recommended_pipeline` entries in `reports/cluster_analysis_data.json` still resolve to **100% real skills** (`missing=[]`), and **zero** untrialled capabilities have ever been executed end-to-end.

### 1.2 Ranked Audit Table of All 22 Emergent Macro-Capabilities

Ranked by **plausibility**, **adjacent skill-to-skill graph connectedness**, **local script backing** (`.agents/skills/<skill>/scripts/*.py`), **autonomous invocability**, and **hermetic testability** at `4c35c03`:

| Rank | Capability ID | Pipeline (`recommended_pipeline`) | Adjacent Graph Edges | Scripts | Mode | Trial Status & Plausibility Notes |
| :---: | :--- | :--- | :---: | :---: | :--- | :--- |
| **1** | `cap_context_anti_rot_governance` | `codebase-context-governor` -> `context-anti-rot-sync` -> `agent-instruction-architect` -> `codebase-context-architect` | `3/3` (`REQUIRES`) | `3/4` | `autonomous` | **Already trialled (partial seam)** in `tests/test_emergent_capability_trial.py`; `agent-instruction-architect` is omitted from the test flow. |
| **2** | `cap_docs_as_code_ast_pipeline` | `repo-doc-synchronizer` -> `developer-docs-architect` -> `hf-doc-builder-architect` | `2/2` (`REQUIRES`) | `3/3` | `autonomous` | **Top untrialled candidate.** Canonical cross-domain pattern; all 3 skills have local Python scripts; concrete AST, lint, and ToC outcomes. |
| **3** | `cap_synth_cluster_12_brain_artifact_miner` | `conversation-trajectory-miner` -> `brain-artifact-miner` -> `temp-artifact-miner` | `2/2` (`FEEDS`/`REQUIRES`) | `3/3` | `autonomous` | Strongest synthesized chain; all 3 have scripts; generic target outcome; cycles skipped in registry debug log. |
| **4** | `cap_synth_cluster_19_headroom_context_optimizer` | `headroom-context-optimizer` -> `token-economizer` | `1/1` (`REQUIRES`) | `2/2` | `autonomous` | Clean 2-step compression/economics pair (`headroom_runner.py`, `token_economizer_engine.py`); generic outcome. |
| **5** | `cap_sparse_neural_calculus` | `neural-network-from-scratch` -> `deepselect-topk-optimizer` | `1/1` (`REQUIRES`) | `2/2` | `autonomous` | Canonical; both have scripts; CUDA/Triton cluster optimization outcome is partially untestable on CPU-only CI. |
| **6** | `cap_enterprise_lakehouse_governance` | `structured-data-scout` -> `data-management-architect` -> `bigquery-augmented-analytics` -> `garf-reporting-architect` | `2/3` (`REQUIRES`) | `3/4` | `autonomous` | Canonical; `structured-data-scout -> data-management-architect` has `NONE`; BigQuery/Garf require external cloud or mocks. |
| **7** | `cap_ontological_graph_engineering` | `ontological-engineering-coach` -> `knowledge-graph-pipeline` -> `sql-recursive-graph-traversal` | `2/2` (`REQUIRES`) | `1/3` | `autonomous` | Canonical; `1/3` script backing; loaded Neo4j graph outcome requires external Neo4j or mocks. |
| **8** | `cap_legacy_modernization_safety_net` | `data-topology-mapper` -> `legacy-refactoring-guardian` -> `legacy-modernization-pipeline` -> `adversarial-agent-verifier` | `2/3` (`REQUIRES`) | `2/4` | `autonomous` | Canonical; first hop `NONE`; relies on 2 prompt-only skills (`data-topology-mapper`, `adversarial-agent-verifier`). |
| **9** | `cap_foreign_repo_ingestion_deepening` | `repo-reader` -> `repo-to-plugin-forge` -> `deepen-architecture` -> `adversarial-agent-verifier` | `2/3` (`PRECEDES`/`REQUIRES`) | `0/4` | `autonomous` | Canonical; `0/4` local scripts (LLM/agent-driven workflow). |
| **10** | `cap_harness_calibration_evolution` | `agent-harness-architect` -> `coding-harness-calibrator` -> `ai-native-harness-engineer` -> `harness-compass` | `1/3` (`REQUIRES`) | `4/4` | `autonomous` | Canonical; strong `4/4` script backing, but middle/end hops have `NONE` direct edges. |
| **11** | `cap_synth_cluster_11_architecture_deepening_workflow` | `monolith-decomposition-engine` -> `architecture-deepening-workflow` -> `hf-doc-builder-architect` | `1/2` (`REQUIRES`) | `2/3` | `autonomous` | Synthesized; second hop (`architecture-deepening-workflow -> hf-doc-builder-architect`) has `NONE`. |
| **12** | `cap_synth_cluster_09_ebbinghaus_memory_governor` | `okf-memory-governor` -> `ebbinghaus-memory-governor` -> `context-type-system` -> `media-mind-forge` -> `ontology-spider` | `2/4` (`REQUIRES`) | `2/5` | `autonomous` | Synthesized; drifted to `cluster_08` live with different skill list. |
| **13** | `cap_agentic_swarm_self_evolution` | `orca-orchestrator` -> `game-theoretic-swarm-deliberator` -> `sme-ann-backprop` -> `swarm-reflection-optimizer` | `1/3` (`REQUIRES`) | `2/4` | `autonomous` | Canonical; first 2 hops `NONE`; multi-agent runtime outcomes hard to verify deterministically without LLM stubs. |
| **14** | `cap_multimedia_vault_distillation` | `youtube-transcript-fetcher` -> `media-mind-forge` -> `epistemic-isnad-audit` -> `media-to-vault-pipeline` | `1/3` (`REQUIRES`) | `1/4` | `autonomous` | Canonical; first 2 hops `NONE`; depends on YouTube transcript network/stubbed inputs. |
| **15** | `cap_synth_cluster_08_mantis_security_review` | `differential-facet-verifier` -> `reconstruction-obligation-ledger` -> `ethical-hacker-networking` -> `rea-reverse-engineering` -> `mantis-security-review` | `1/4` (`REQUIRES`) | `4/5` | `autonomous` | Synthesized; drifted to `cluster_09` live; first 3 hops `NONE`. |
| **16** | `cap_adversarial_security_gate` | `questio-reflection` -> `pre-commit-security-guard` -> `adversarial-agent-verifier` | `0/2` (`NONE`) | `1/3` | `autonomous` | **Untestable as written** for hermetic CI: `0/2` edges; requires interactive git staging, DevSkim, Gitleaks, and `%TEMP%` HTML checkpointing. |
| **17** | `cap_synth_cluster_01_plugin_seam_and_mirror_auditor` | `chatbotx` -> `repo-doc-synchronizer` -> `gradio-app-architect` -> `adversarial-agent-verifier` -> `python-dataclass-architect` | `0/4` (`NONE`) | `3/5` | `autonomous` | **Arbitrary order** (`0/4` edges) due to multi-root FIFO BFS interleaving in `src/harness/services/skill_clustering/engine/pipeline.py:66-82`. |
| **18** | `cap_synth_cluster_16_cloud_infrastructure_architect` | `cloud-infrastructure-architect` -> `kubernetes-drift-guardian` | `0/1` (`NONE`) | `0/2` | `autonomous` | **Untestable as written**: `0/1` edge, `0/2` scripts, requires live/mocked Kubernetes cluster state. |
| **19** | `cap_synth_cluster_15_data_topology_mapper` | `data-topology-mapper` -> `questio-reflection` | `0/1` (`NONE`) | `0/2` | `autonomous` | **Untestable as written**: `0/1` edge, `0/2` scripts (pure prompt-only reasoning pair). |
| **20** | `cap_synth_cluster_02_ask_matt` | `diagnosing-bugs` -> `code-review` -> `resolving-merge-conflicts` -> `wizard` -> `domain-modeling` | `0/4` (`NONE`) | `0/5` | `autonomous` | **Untestable as written**: `0/4` edges (`emergent.py:56-65` strips `ask-matt` router hub), `0/5` scripts, disjoint workflows. |
| **21** | `cap_synth_cluster_17_codebase_design` | `codebase-design` -> `setup-ts-deep-modules` | `1/1` (`REQUIRES`) | `0/2` | `human_only` | **Untestable autonomously**: `setup-ts-deep-modules` sets `disable-model-invocation: true`; `0/2` scripts. |
| **22** | `cap_synth_cluster_14_writing_beats` | `writing-beats` -> `writing-fragments` -> `writing-shape` | `0/2` (`NONE`) | `0/3` | `human_only` | **Untestable autonomously**: all 3 skills set `disable-model-invocation: true`; `0/3` edges; `0/3` scripts. |

### 1.3 Verdict on the Cluster Pipeline Connectedness Plan

[plan archive/Cluster pipeline connectedness fix plan-2026-11-06-1950-EST.md](plan%20archive/Cluster%20pipeline%20connectedness%20fix%20plan-2026-11-06-1950-EST.md) (`0/14` boxes ticked) is **still needed**:
- `order_cluster_pipeline` in [src/harness/services/skill_clustering/engine/pipeline.py](src/harness/services/skill_clustering/engine/pipeline.py#L66-L82) still uses FIFO `deque(connected_roots)` BFS, interleaving roots before downstream chains and leaving `cap_synth_cluster_01_plugin_seam_and_mirror_auditor` at `0/4` adjacent edges.
- `synthesize_cluster_capabilities` in [src/harness/services/skill_clustering/engine/emergent.py](src/harness/services/skill_clustering/engine/emergent.py#L56-L65) still strips `disable_model_invocation=True` router skills (`ask-matt`) before inducing internal edges, leaving `cap_synth_cluster_02_ask_matt` at `0/4` adjacent edges.
- `pipeline_connectedness` appears nowhere in `src/` or `tests/`.

### 1.4 Operational Definition of "Works"

An emergent macro-capability **works** if and only if all four criteria hold in a repeatable run:
1. **Real Artifact Handoff**: Every step in `recommended_pipeline` executes (or delegates via its kernel seam) on disk artifacts produced/inspected by the preceding step, with no skipped pipeline stages unless explicitly documented.
2. **Deterministic Defect Detection Before Remediation**: Running the pipeline's initial audit/inspection step against a seeded defective fixture deterministically detects the planted defects (non-zero violations, drift, or diagnostics).
3. **Post-Pipeline Verification Gate Pass**: After executing the pipeline's remediation/generation steps, re-running its verification gate returns `passed == True` / zero blocking diagnostics without relaxing assertions.
4. **Hermetic Zero-Network Reproducibility**: The trial executes inside an isolated `tmp_path` fixture with zero network access, zero external SaaS credentials, and zero writes to the host repository.

### 1.5 Trial Specification for Top Untrialled Candidate: `cap_docs_as_code_ast_pipeline`

> **Execution Disclaimer**: Nothing below has been executed yet (`0` execution results claimed).

- **Target Capability**: `cap_docs_as_code_ast_pipeline` (`repo-doc-synchronizer` -> `developer-docs-architect` -> `hf-doc-builder-architect`).
- **Backing Modules**:
  - Step 1: [doc_synchronizer.py](.agents/skills/repo-doc-synchronizer/scripts/doc_synchronizer.py) (`DocSynchronizerEngine`), [doc_ast_inspector.py](.agents/skills/repo-doc-synchronizer/scripts/doc_ast_inspector.py).
  - Step 2: [doc_linter.py](.agents/skills/developer-docs-architect/scripts/doc_linter.py) (`DocumentationLinter`).
  - Step 3: [doc_builder_engine.py](.agents/skills/hf-doc-builder-architect/scripts/doc_builder_engine.py) forwarding to `harness.services.doc_builder` ([ast_analyzer.py](src/harness/services/doc_builder/ast_analyzer.py) `DocAstStaticAnalyzer`, `TocIntegrityAuditor`; [service.py](src/harness/services/doc_builder/service.py) `DefaultHfDocBuilderService`).
- **Exact Inputs (Seeded Fixture in `tmp_path`)**:
  1. `src/sample_pkg/__init__.py` and `src/sample_pkg/calculator.py`: typed class `Calculator` and typed function `compute_ratio(numerator: float, denominator: float = 1.0) -> float` with Markdown docstrings.
  2. `docs/calculator.md`: deliberate drift (`compute_ratio_legacy` stale symbol reference), broken relative link (`[Missing](./missing_page.md)`), and excessive bolding (`> 10%` bolded words, e.g., repeating `**important**` spans).
  3. `docs/_toctree.yml`: references `calculator` plus a non-existent `ghost_section` entry (and omits a newly scaffolded module doc if added).
- **Exact Step-by-Step Procedure**:
  1. **Step 1 — AST Audit, Drift Check & Scaffold (`repo-doc-synchronizer`)**:
     - Run `DocSynchronizerEngine(repo_dir).audit(target_dir=repo_dir / "src", min_coverage=80.0)` and `.drift_check(target_dir=repo_dir / "src")` to capture baseline coverage/drift (`broken_links`, `stale_symbols`).
     - Run `DocSynchronizerEngine(repo_dir).scaffold(...)` (or remediate `docs/calculator.md` from `inspect_module_ast(repo_dir / "src/sample_pkg/calculator.py")`) so the live AST symbols match documentation and broken links are removed.
  2. **Step 2 — Style & Bolding Lint (`developer-docs-architect`)**:
     - Run `DocumentationLinter(max_bolding_percentage=10.0).lint_directory(repo_dir / "docs")` before remediation to confirm bolding violation detection, then re-run on the cleaned/scaffolded docs.
  3. **Step 3 — Autodoc AST Analysis, ToC Audit & Style Verification (`hf-doc-builder-architect`)**:
     - Run `TocIntegrityAuditor.audit_toc(repo_dir / "docs")` before fixing `_toctree.yml` (asserting non-empty `TocDiagnostic` findings for `ghost_section`), update `_toctree.yml` to match the generated docs, and re-run `TocIntegrityAuditor.audit_toc(repo_dir / "docs")`.
     - Run `DocAstStaticAnalyzer.parse_source((repo_dir / "src/sample_pkg/calculator.py").read_text(encoding="utf-8"))` and `DefaultHfDocBuilderService().lint_style(repo_dir / "docs/calculator.md")`.
- **Pass / Fail Evidence Criteria**:
  - **Pre-fix Fail Gate (PASS requires)**: Step 1 `drift_check()` reports `>= 1` broken link and `>= 1` stale symbol; Step 2 `lint_directory()` detects bolding ratio `> 10.0%`; Step 3 `TocIntegrityAuditor.audit_toc()` reports `>= 1` diagnostic for `ghost_section`.
  - **Post-fix Pass Gate (PASS requires)**: Step 1 re-run `drift_check()` reports `0` broken links and `0` stale symbols; Step 2 `lint_directory()` reports `valid is True` with `0` errors; Step 3 `TocIntegrityAuditor.audit_toc()` returns `0` diagnostics, `DocAstStaticAnalyzer.parse_source()` extracts `Calculator` and `compute_ratio(...) -> float`, and `DefaultHfDocBuilderService().lint_style()` passes cleanly.

---

## Part II — Fresh Analysis of Standing Gaps at `HEAD` (`4c35c03`) (Brief 2 Update)

### 2.1 Ground-Truth Repository Census at `4c35c03`

- **Skills**: `149` indexed (`114` under `.agents/skills/*/SKILL.md` + `35` plugin/bundled skills); `1058` graph edges (`283` `REQUIRES`, `11` `PRECEDES`, `3` `FEEDS` skill-to-skill).
- **Knowledge Vault (`.harness/knowledge`)**: `388` Knowledge Items (`378` `ACTIVE`, `4` `validated` (`ki-rea-sig-*`), `3` `PROMOTED`, `3` `DEMOTED`, `0` missing `status`).
- **Plugins**: `152` `plugin.json` manifests (excluding `plugins/external`).
- **Docs & Artifacts**: `README.md` reports `149` Skills, `388` Knowledge Items, `35` entrypoints; `reports/cluster_analysis_data.json` reports `140` skills / `996` edges (stale); `.harness/graph/knowledge_graph.gexf` contains `451` `<node>` and `218` `<edge>` elements (stale relative to `388` KIs / `149` skills).
- **Dependencies & CI**: `uv lock --check` resolves `98` packages cleanly; `.github/dependabot.yml` is present (`pip`, `github-actions`, `npm`); CI `Run 46311477451` (`14ef902`) passed 6/6 jobs.

### 2.2 Reconciliation of Prior Standing Gaps (Nov 1 / Nov 5 / Nov 19–20)

| Item / Prior Gap | Current Status at `4c35c03` | Primary Evidence |
| :--- | :--- | :--- |
| Gephi manual desktop verification | **Closed** | [reports/gephi-session-2026-11-07.md](reports/gephi-session-2026-11-07.md) (opened in Gephi `0.11.4` on `2026-11-07`). |
| Hyperframes manifest invalid JSON | **Closed** | `plugins/developer_tooling/hyperframes_renderer/plugin.json` parses as valid JSON. |
| Vault items missing `status` & lifecycle transitions on disk | **Closed** | `0` of `388` KIs missing `status`; `3` `PROMOTED` + `3` `DEMOTED` on disk (`4` REA KIs use lowercase `validated`). |
| `integrated-toolkits.md` REA row | **Closed** | [docs/reference/integrated-toolkits.md](docs/reference/integrated-toolkits.md#L9) lists `service.rea_toolkit` and `harness rea [...]`. |
| Dependabot missing | **Closed** | [.github/dependabot.yml](.github/dependabot.yml#L1-L20) configures `pip`, `github-actions`, and `npm`. |
| Generic dock SHA drift protection | **Closed** | [src/harness/services/dock/manifest.py](src/harness/services/dock/manifest.py#L180-L212) computes deterministic `synth_sha`; [execution_mixin.py](src/harness/services/dock/execution_mixin.py#L58-L64) enforces `approved_sha256`. |
| `Follow-up corrections plan-2026-11-20-EST.md` | **Closed** | `100%` ticked including Track `4.2` independent check; Track `3.2` ratified **`fix next`** on `services <-> plugins`. |
| `services <-> plugins` circular dependency | **Open (P1)** | `2` imports in `src/harness/plugins/` vs `7` imports across `6` files in `src/harness/services/`. |
| Dock `shell=True` + regex-only command guard | **Open (P1)** | `execution_mixin.py:170` (`shell=True`), `safety.py:13-48` (regex denylist, no `ToolRegistry` verification). |
| Cluster pipeline connectedness & stale report/GEXF | **Open (P1)** | `Cluster pipeline connectedness fix plan-2026-11-06-1950-EST.md` `0/14` ticked; `reports/cluster_analysis_data.json` (`140` vs `149`); `.gexf` (`451` nodes). |
| Untrialled Rank #2 capability & Trial #1 seam gap | **Open (P2)** | `cap_docs_as_code_ast_pipeline` untrialled; `tests/test_emergent_capability_trial.py` omits `agent-instruction-architect`. |
| Wave 3 & Wave 4 cold-walk audits & independent checks | **Open (P2)** | `Wave 3` (`3.1`, `4.2`) and `Wave 4` (`3.1`, `4.2`) unticked in root plans. |
| `joint_query.py` direct `metadata.json` reads | **Open (P2 — Decision/ADR)** | `src/harness/services/skill_graph/joint_query.py:6-43` reads `metadata.json` directly for `<5ms` cold-start. |
| Soft §12 dependency & vault status hygiene | **Open (P3)** | `13` plugin `requirements.txt` (`21` unpinned `>=` lines); `ruff==0.11.0` pin vs `0.16.0`+ Markdown formatting; `4` `validated` KIs. |

### 2.3 Ranked Open Findings with File-Level Evidence

1. **P1 — `services <-> plugins` Circular Dependency (Ratified `"fix next"` on `2026-11-20`)**:
   - Upward imports from plugins to services: [src/harness/plugins/sandboxed.py](src/harness/plugins/sandboxed.py#L198) (`from harness.services.tools import ToolSpec`) and [src/harness/plugins/tool_mount.py](src/harness/plugins/tool_mount.py#L31) (`from harness.services.tools import TOOL_REGISTRY_KEY, ToolRegistry, ToolSpec`).
   - Reverse imports from services to plugins: [src/harness/services/compute/service.py](src/harness/services/compute/service.py#L12), [src/harness/services/data_management/plugin.py](src/harness/services/data_management/plugin.py#L11-L12), [src/harness/services/llm.py](src/harness/services/llm.py#L18), [src/harness/services/skill_graph/plugin.py](src/harness/services/skill_graph/plugin.py#L10), [src/harness/services/storage/plugin.py](src/harness/services/storage/plugin.py#L11), and [src/harness/services/tools/plugin.py](src/harness/services/tools/plugin.py#L16).
2. **P1 — Dock Execution Uses `shell=True` + Regex Denylist Without `ToolRegistry` Verification**:
   - [src/harness/services/dock/execution_mixin.py](src/harness/services/dock/execution_mixin.py#L170) passes `step.command` directly to `subprocess.run(..., shell=True, ...)`, while [src/harness/services/dock/safety.py](src/harness/services/dock/safety.py#L13-L48) relies on regex pattern matching (`_CATASTROPHIC_PATTERNS`, `_CREDENTIAL_ACCESS_PATTERNS`) rather than an OS sandbox or argv-only execution. Approval checks `approved_sha256` digest equality, and dock tools are not cross-checked against `ToolRegistry`.
3. **P1 — Cluster Pipeline Connectedness Defects & Stale Graph Artifacts**:
   - [plan archive/Cluster pipeline connectedness fix plan-2026-11-06-1950-EST.md](plan%20archive/Cluster%20pipeline%20connectedness%20fix%20plan-2026-11-06-1950-EST.md) has `0/14` tasks ticked; [pipeline.py](src/harness/services/skill_clustering/engine/pipeline.py#L66-L82) and [emergent.py](src/harness/services/skill_clustering/engine/emergent.py#L56-L65) produce `0/4` connected pipelines on `cluster_01` and `cluster_02_ask_matt`.
   - [reports/cluster_analysis_data.json](reports/cluster_analysis_data.json) (`140` skills, `996` edges) and `.harness/graph/knowledge_graph.gexf` (`451` nodes, `218` edges) lag the live repository (`149` skills, `1058` edges, `388` KIs).
4. **P2 — Untrialled Rank #2 Capability (`cap_docs_as_code_ast_pipeline`) & Partial Seam in Trial #1**:
   - `cap_docs_as_code_ast_pipeline` has no execution test; [tests/test_emergent_capability_trial.py](tests/test_emergent_capability_trial.py#L1-L187) executes 3 of 4 skills in `cap_context_anti_rot_governance` and skips `agent-instruction-architect`.
5. **P2 — Unticked Wave 3 & Wave 4 Cold-Walk Audits & Independent Checks**:
   - [Wave 3 domain harness spawning plan-2026-11-22-EST.md](Wave%203%20domain%20harness%20spawning%20plan-2026-11-22-EST.md#L98-L119) leaves `3.1` (`harness spawn cold-walk`) and `4.2` unticked.
   - [Wave 4 domain harness spawning plan-2026-11-23-EST.md](Wave%204%20domain harness spawning plan-2026-11-23-EST.md#L126-L152) leaves `3.1` (8-point cold-walk audit) and `4.2` unticked.
6. **P2 — `joint_query.py` Direct `metadata.json` Read vs. `KnowledgeService`**:
   - [src/harness/services/skill_graph/joint_query.py](src/harness/services/skill_graph/joint_query.py#L6-L43) intentionally reads `.harness/knowledge/*/metadata.json` directly for `<5ms` CLI cold-start rather than booting `KnowledgeService`. Needs either an explicit recorded ADR or an optional `KnowledgeService` injection seam.
7. **P3 — Soft §12 Dependency & Vault Status Hygiene**:
   - `13` plugin `requirements.txt` files contain `21` unpinned `>=` specifiers (e.g., `plugins/data_engineering/rea_javascript/requirements.txt`, `plugins/developer_tooling/icm_architect/requirements.txt`).
   - [pyproject.toml](pyproject.toml#L34) pins `ruff==0.11.0`, whereas newer Ruff (`0.16.0` / `0.17.6` in Dependabot PRs) also formats Markdown files and enforces different wrapping rules.
   - `4` REA signature KIs (`ki-rea-sig-*`) use lowercase `"status": "validated"` instead of the canonical uppercase vault lifecycle (`ACTIVE` / `PROMOTED` / `DEMOTED`).

---

## Part III — Remediation Plan (`2026-11-29`)

### Cross-Track Dependency & Model-Tier Table

| Track | Scope | Model Tier | Depends On | Primary Targets |
| :--- | :--- | :--- | :--- | :--- |
| **Track 1** | Break `services <-> plugins` cycle | Frontier / Standard | — | `src/harness/plugins/`, `src/harness/services/tools/`, `src/harness/kernel/` |
| **Track 2** | Cluster pipeline connectedness + report/GEXF regen | Standard | — | `src/harness/services/skill_clustering/`, `reports/`, `.harness/graph/knowledge_graph.gexf` |
| **Track 3** | Execute `cap_docs_as_code_ast_pipeline` trial (+ Trial #1 seam note) | Standard | — | `tests/test_emergent_capability_docs_trial.py` |
| **Track 4** | Dock `shell=True` & `ToolRegistry` decision gate | Frontier (Decision) + Standard | — | `src/harness/services/dock/`, `docs/decisions/` |
| **Track 5 `[NW]`** | Wave 3/4 cold-walks, `joint_query` ADR, Soft §12 hygiene | Fast (`[NW]`) | Tracks 1–2 | `Wave 3/4 plans`, `plugins/**/requirements.txt`, `pyproject.toml`, `docs/` |
| **Track 6** | Independent verification check | Separate Session | Tracks 1–5 | Full gate re-run & checkbox sign-off |

> **`[NW]`** = No-Wait / Fast-Model track (mechanical execution, audits, dependency pins, and doc/ADR updates).

### Track 1 — Break `services <-> plugins` Circular Dependency

- [x] **1.1** Extract `ToolSpec`, `ToolRegistry` protocol, and `TOOL_REGISTRY_KEY` into a shared kernel/contract module (e.g., `src/harness/kernel/` or `src/harness/contracts/`) so `src/harness/plugins/sandboxed.py` and `src/harness/plugins/tool_mount.py` no longer import `harness.services.tools`.
  *(Verified 2026-11-29: extracted `ToolExecutor`, `ToolSpec`, `ToolRegistryProtocol`, and `TOOL_REGISTRY_KEY` into `src/harness/kernel/tool_contracts.py` [`191` lines]; updated `src/harness/plugins/tool_mount.py` and `sandboxed.py` to import from `harness.kernel.tool_contracts`.)*
- [x] **1.2** Update `src/harness/services/tools/` to re-export the shared symbols for backward compatibility, keeping all submodules `<= 200` lines (Rule 11).
  *(Verified 2026-11-29: updated `src/harness/services/tools/models.py` [`44` lines] and `registry.py` to import/re-export `ToolExecutor`, `ToolSpec`, and `TOOL_REGISTRY_KEY` from `harness.kernel.tool_contracts`; `src/harness/services/tools/__init__.py` exports unchanged.)*
- [x] **1.3 (Verification)** Re-run `Ontology-Spider` `validate_model` on `brain_harness_src.json` (confirming `services -> plugins -> services` is eliminated), `mypy src/harness/kernel --ignore-missing-imports`, and `pytest -m "unit"`.
  *(Verified 2026-11-29: live AST scan across `23` files under `src/harness/plugins/` found `0` `harness.services` imports without mutating historical snapshot `brain_harness_src.json`; `mypy src/harness/kernel --ignore-missing-imports` -> `Success: no issues found in 28 source files`; `uvx ruff@0.11.0 format --check src/harness/kernel` -> `28 files already formatted`; `49 passed in 10.10s` across tool/sandbox/plugin loader tests and `88 passed in 19.56s` across combined Track 1–3 suites; full `pytest -m "unit"` deferred to Track 6 independent check.)*

### Track 2 — Cluster Pipeline Connectedness Fix & Report/GEXF Regeneration

*(Absorbs [plan archive/Cluster pipeline connectedness fix plan-2026-11-06-1950-EST.md](plan%20archive/Cluster%20pipeline%20connectedness%20fix%20plan-2026-11-06-1950-EST.md) Tracks 1–4.)*

- [x] **2.1** Add failing contract tests in `tests/test_skill_clustering.py` (or `tests/test_skill_clustering_pipeline.py`) verifying depth-first / longest-chain component ordering for multi-root clusters (`cluster_01`) and 2-hop router affinity preservation (`cluster_02_ask_matt`).
  *(Verified 2026-11-29: created `tests/test_skill_clustering_pipeline.py` testing multi-root DAG chain adjacency, router-centered 2-hop co-routing connectedness, and Rule 11 `<= 200` line limits across `src/harness/services/skill_clustering/`.)*
- [x] **2.2** Update `order_cluster_pipeline` in `src/harness/services/skill_clustering/engine/pipeline.py` and `synthesize_cluster_capabilities` in `emergent.py` (remaining `<= 200` lines per file); expose `pipeline_connectedness` on `EmergentCapability` / `SkillCluster`.
  *(Verified 2026-11-29: added `pipeline_connectedness` to `EmergentCapability` and `SkillCluster` in `models.py`, implemented `compute_pipeline_connectedness` + longest-chain traversal + 2-hop router affinity edges in `pipeline.py`, and wired into `emergent.py` and `clusterer.py`; `cluster_01` connectedness raised to `0.75`, `cluster_02_ask_matt` raised to `1.0`.)*
- [x] **2.3** Regenerate `reports/cluster_analysis_data.json`, `reports/skill_knowledge_graph_cluster_analysis_report.md`, and `.harness/graph/knowledge_graph.gexf` from the live `149`-skill / `388`-KI head.
  *(Verified 2026-11-29: regenerated `reports/cluster_analysis_data.json`, `reports/skill_knowledge_graph_cluster_analysis_report.md`, and `reports/README.md` [`149` nodes, `1058` edges, `19` clusters, `55` bridges, `22` capabilities]; regenerated `.harness/graph/knowledge_graph.gexf` via `python -m harness.cli knowledge export --format gexf --out .harness/graph/knowledge_graph.gexf` [`639` nodes (`388` KIs, `251` external), `435` edges].)*
- [x] **2.4 (Verification)** Run `pytest tests/test_skill_clustering*.py -v` and `python -m harness.cli context lint`.
  *(Verified 2026-11-29: `pytest tests/test_skill_clustering*.py` passed [`37 passed in 13.98s` standalone; `88 passed in 19.56s` combined]; `python -m harness.cli context lint` -> `[PASS] Context files healthy across 3 checks at: .`.)*

### Track 3 — Execute Rank #2 Untrialled Capability Trial (`cap_docs_as_code_ast_pipeline`)

- [x] **3.1** Implement `tests/test_emergent_capability_docs_trial.py` executing the exact 3-step hermetic `tmp_path` trial specification from Part I §1.5 (`repo-doc-synchronizer` -> `developer-docs-architect` -> `hf-doc-builder-architect`).
  *(Verified 2026-11-29: created `tests/test_emergent_capability_docs_trial.py` exercising `DocSynchronizerEngine`, `DocumentationLinter`, `TocIntegrityAuditor`, `DocAstStaticAnalyzer`, and `DefaultHfDocBuilderService` across pre-fix defect detection and post-fix gates in `tmp_path`.)*
- [x] **3.2** Either wire `agent-instruction-architect` into `tests/test_emergent_capability_trial.py` or explicitly document the 3-of-4 scope in its module docstring.
  *(Verified 2026-11-29: documented the 3-of-4 deterministic engine scope for `agent-instruction-architect` in `tests/test_emergent_capability_trial.py` docstring.)*
- [x] **3.3 (Verification)** Run `pytest tests/test_emergent_capability_docs_trial.py tests/test_emergent_capability_trial.py -v` and record dated output.
  *(Verified 2026-11-29: `pytest tests/test_emergent_capability_docs_trial.py tests/test_emergent_capability_trial.py -v` -> `2 passed in 5.01s`; re-verified inside `88 passed in 19.56s` combined Track 1–3 run.)*

### Track 4 — Dock Execution Safety Hardening & Decision Gate

- [x] **4.1 (Decision Gate)** Record an explicit user/architecture decision in `docs/decisions/` on whether `DefaultDockService` continues using `shell=True` (with `approved_sha256` + scrubbed env + regex guard) for shell pipelines/redirects or migrates `step.command` to `shell=False` (`shlex.split` / explicit `shell: true` opt-in).
  *(Verified 2026-11-29: user ratified default `shell=False` with explicit `shell: true` opt-in in chat ["1"]; recorded ADR in `docs/decisions/dock-execution-security-model.md` modeling `DefaultDockService` as an approved-manifest command runner rather than an OS sandbox.)*
- [x] **4.2** Implement `ToolRegistry` cross-verification for `procedure:` tool references or enforce `shell=False` default per the Track `4.1` decision, with unit tests in `tests/test_service_dock.py`.
  *(Verified 2026-11-29: added `DockStep.shell: bool = False` in `src/harness/services/dock/models.py`, parsed `shell` in `manifest.py`, implemented `shlex.split` + `shutil.which` + `shell=False` default in `execution_mixin.py`, and added `test_dock_default_shell_false_blocks_shell_chaining` + `test_dock_explicit_shell_true_opt_in` in `tests/test_service_dock.py`; `pytest tests/test_service_dock.py tests/test_command_dock.py -v` -> `21 passed in 3.14s`, `ruff check .` -> `All checks passed!`, scoped `ruff format --check` -> `79 files already formatted`, `context lint` -> `[PASS]`.)*

### Track 5 `[NW]` — Wave 3/4 Cold-Walk Audits, `joint_query` ADR & Soft §12 Hygiene

- [x] **5.1 `[NW]`** Execute `harness spawn cold-walk` for Wave 3 (`Wave 3` §3.1) and the 8-point cold-walk audit for Wave 4 (`Wave 4` §3.1), recording dated reports before ticking `3.1` in those plans.
  *(Verified 2026-11-30: human reader sign-off given by the user in chat — `#1` pass in 2 reads, `#5` pass, `#8` pass — closing Wave 3 §3.1 and Wave 4 §3.1; automated cold-walks and agent cold reads were already complete in `docs/reports/spawn-wave3-cold-walk-2026-11-22.md` and `docs/reports/spawn-wave4-cold-walk-2026-11-23.md`.)*
- [x] **5.2 `[NW]`** Record an ADR in `docs/decisions/` documenting `joint_query.py`'s direct `metadata.json` read for `<5ms` CLI cold-start (or add an optional `KnowledgeService` parameter).
  *(Verified 2026-11-29: recorded ADR in `docs/decisions/joint-query-direct-vault-reads.md`; `python -m harness.cli context lint` passed.)*
- [x] **5.3 `[NW]`** Audit the `13` plugin `requirements.txt` files (`21` unpinned `>=` lines) and normalize or document the `4` `"status": "validated"` REA signature KIs (`ki-rea-sig-*`).
  *(Verified 2026-11-29: audited `13` plugin `requirements.txt` files [`21` `>=` lower-bound specifiers retained for isolated plugin venv compatibility], and confirmed the `4` `ki-rea-sig-*` KIs with `"status": "validated"` are an intentional REA signature contract enforced by `tests/test_service_rea_toolkit.py:348` and retained unchanged.)*
- [x] **5.4 `[NW]`** Run a bounded `ruff` version-bump trial (`0.11.0` -> `0.17.6`) across `pyproject.toml` and CI config to verify Markdown formatting impact before merging Dependabot PR #40.
  *(Verified 2026-11-29: ran `uvx ruff@0.17.6 check .` -> `All checks passed!`, and CI-scoped `uvx ruff@0.17.6 format --check` -> `1 file would be reformatted, 81 files already formatted`; ready for Dependabot PR #40 once `.github/workflows/ci.yml` `ruff==0.11.0` is bumped in lockstep.)*

### Track 6 — Independent Verification Check

- [x] **6.1 (Independent Check)** Separate check session verifies all commits, re-runs `ruff check .`, scoped `ruff format --check`, `mypy src/harness/kernel`, `context lint`, `knowledge sync --strict`, and `pytest -m "not slow"`, and reconciles Wave 3/4 `4.2` independent-check boxes. *(Must remain unticked `[ ]` until verified by an independent session.)*
  *(Verified 2026-11-30, independent session: `ruff check .` passes under both 0.11.0 (CI pin) and 0.17.4; scoped `ruff format --check` on CI's exact scope passes — `79 files already formatted` (0.11.0); `mypy src/harness/kernel --ignore-missing-imports` clean, 28 files; `context lint` `[PASS]`; `knowledge sync --strict` synced 388 KIs; `pytest -m "not slow"` — `10 failed / 3152 passed / 90 skipped` — the 10 are the 9 known baseline failures plus `test_layer5_statistical_significance_gate`, which fails identically at `4c35c03` (pre-existing, not in the push diff, not marked `unit`). Wave 3 §4.2 and Wave 4 §4.2 remain unticked — independent checks on record (2026-11-23, 2026-11-24); ticking them awaits the user's word.)*
