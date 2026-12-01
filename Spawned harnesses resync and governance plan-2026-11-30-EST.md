# Spawned Harnesses Resync & Governance Plan — 2026-11-30-EST

- **Audited Harnesses State**: `D:\GitHub\harnesses` (`spawned-harnesses` @ `762b29f`, `21` domain harnesses)
- **Audited Prime Head**: `SpectreDeath/Brain-Harness` `main` (`1cf1d34`)
- **Verified Baseline (`2026-11-30`)**: `21/21` registered in `D:\GitHub\harnesses\.spawns\registry.json` (`RUNNING`), `21/21` `IcmAuditor` `10/10` (`0` violations), `0` broken links across all `21` harnesses (`IcmVerifier`), `0/21` surface drift (`check_materialized_drift`), `21/21` `dock.yaml` valid and `shell=False` compatible, and `21/21` passing local `pytest -q tests`.

> **Evidence Rule**: Tick no checkbox without commit+test, dated live output, or a written user decision recorded verbatim. Track 5 (Independent Verification Check) must remain unticked `[ ]` in any authoring or execution session.

---

## Track 0 — Decision Gates (User Picks Required Before Tracks 2 & 4)

- [x] **0.1 Triage disposition for the `5` pending Phase-6 pilot proposals in `D:\GitHub\harnesses\.spawns\registry.json`:**
  1. `prop_phase6-pilot-reliability_f356447d` -> `ki-spawn-agent_orchestration-phase6-pilot-reliability` (`harness-agent-reliability`)
  2. `prop_phase6-pilot-distiller_8bf65888` -> `ki-spawn-knowledge_distillation-phase6-pilot-distiller` (`harness-repo-distiller`)
  3. `prop_phase6-pilot-memory_2afc1f5c` -> `ki-spawn-memory_and_epistemics-phase6-pilot-memory` (`harness-memory-graph`)
  4. `prop_phase6-pilot-arch_68d76921` -> `ki-spawn-architecture-phase6-pilot-arch` (`harness-arch-modernizer`)
  5. `prop_phase6-pilot-forensics_8171024e` -> `ki-spawn-security_and_forensics-phase6-pilot-forensics` (`harness-security-forensics`)

  - *(Verified 2026-11-30: user ratified recommendation `(a)` adopt all `5` into live `.harness/knowledge` in visible chat ["yes"].)*

- [x] **0.2 Scope decision for the `40` unbundled Prime skills (`74/114` currently bundled across the `21` harnesses):**
  - *(Verified 2026-11-30: user ratified recommendation `(b)` backfill adjacent skills into existing blueprints and skip Wave 5 ["yes"]; scoped during Track 4 execution to `3` high-value adjacent skills within `HARD_MAX_BLUEPRINT_SKILLS = 6`.)*

---

## Track 1 `[NW]` — Resync the 4 Drifted Harnesses Against Prime `main` (P1)

*(No decision gate required; preserves all Phase-6 pilot domain artifacts from `762b29f`.)*

- [x] **1.1 Sync the `5` drifted bundled skill scripts** in `D:\GitHub\harnesses` to match Brain Harness `main` (`1cf1d34`), picking up portable `Path.home()` paths and backward-compatible re-exports:
  - `D:\GitHub\harnesses\harness-mind-artifact-miner\.agents\skills\brain-artifact-miner\scripts\brain_artifact_miner.py`
  - `D:\GitHub\harnesses\harness-repo-distiller\.agents\skills\brain-artifact-miner\scripts\brain_artifact_miner.py`
  - `D:\GitHub\harnesses\harness-repo-distiller\.agents\skills\conversation-trajectory-miner\scripts\trajectory_miner.py`
  - `D:\GitHub\harnesses\harness-literature-media-forge\.agents\skills\media-to-vault-pipeline\scripts\media_pipeline_cli.py`
  - `D:\GitHub\harnesses\harness-skill-factory\.agents\skills\agent-skills-architect\scripts\skill_ci_linter.py`
  *(Verified 2026-11-30: synced all `5` scripts from `.agents/skills` in Prime while preserving all Phase-6 pilot artifacts.)*
- [x] **1.2 Refresh spawn tree digests and registry entries** (`skill_digests` and `tree_sha256` inside each harness's `.harness` digest file and `D:\GitHub\harnesses\.spawns\registry.json`) for those `4` resynced harnesses so `check_materialized_drift` reports `drifted: false`.
  *(Verified 2026-11-30: refreshed `.harness/spawn_tree_digest.json` and `D:\GitHub\harnesses\.spawns\registry.json`; `check_materialized_drift` returned `drifted=False` on all `4` harnesses.)*
- [x] **1.3 (Verification)** Confirm `0` bundled skill script drift vs. Brain Harness `main`, `0/21` `drifted`, `21/21` `IcmAuditor` `10/10`, `0` broken links, and `21/21` local `pytest -q tests` passing.
  *(Verified 2026-11-30: full 21-harness fleet audit reported `script_drift=0`, `drifted=0`, `icm_bad=0`, `broken_links_total=0`, `pytest_fail=0`.)*

---

## Track 2 `[NW]` — Triage the 5 Pending Phase-6 Pilot Proposals (P2, Depends on `0.1`)

- [x] **2.1 Execute `harness spawn adopt` / `harness spawn reject`** per the Track `0.1` pick across all `5` pending proposals, leaving `0` pending proposals in `D:\GitHub\harnesses\.spawns\registry.json`.
  *(Verified 2026-11-30: ran `python -m harness.cli spawn adopt --save-dir "D:\GitHub\harnesses\.spawns" --reviewer human` on all `5` pending proposals; all `5` transitioned to `adopted`, leaving `pending_proposals=0`.)*
- [x] **2.2 (Verification)** If any proposals are adopted into live `.harness/knowledge`, run `python -m harness.cli knowledge sync --strict`, `python -m harness.cli context lint`, and update KI count assertions in `README.md`, `USER_MANUAL.md`, and `tests` as needed.
  *(Verified 2026-11-30: `python -m harness.cli knowledge sync --strict` -> `393 Knowledge Item(s)` synced; updated `README.md` and `USER_MANUAL.md` to `**393 Knowledge Items**`; `python -m harness.cli context lint` -> `[PASS]`; `tests/test_track4_track5_vault_integrity.py` passed inside the `51 passed` Prime suite.)*

---

## Track 3 — Non-Pipeline ICM Step-Token Telemetry (P3)

*(No decision gate required.)*

- [x] **3.1 Extend `IcmAuditor.audit_workspace` in `src/harness/services/icm_architect/auditor.py`** so `estimated_step_tokens` reports cold-read / index token budgets across all 5 ICM forms (`system_map`, `context_map`, `record_library`, and `knowledge_bundle` in addition to `pipeline`).
  *(Verified 2026-11-30: added `_estimate_non_pipeline_tokens` in `src/harness/services/icm_architect/auditor.py` computing per-working-folder markdown token estimates with `root_context` fallback.)*
- [x] **3.2 Add unit tests in `tests/test_icm_workspace_architect.py`** asserting non-empty `estimated_step_tokens` across all 5 ICM forms, and run the updated auditor across all `21` harnesses in `D:\GitHub\harnesses`.
  *(Verified 2026-11-30: added non-empty/positive `estimated_step_tokens` assertions to `test_scaffold_form_all_five_canonical_forms_audit_clean` across all 5 forms; 21-harness fleet audit reported `empty_step_tokens=0`.)*
- [x] **3.3 (Verification)** Run `pytest tests/test_icm_workspace_architect.py -v`, `uvx ruff@0.11.0 check .`, and `python -m harness.cli context lint`.
  *(Verified 2026-11-30: `pytest tests/test_icm_workspace_architect.py -v` -> `12 passed in 2.50s`; `uvx ruff@0.11.0 check .` -> `All checks passed!`; `python -m harness.cli context lint` -> `[PASS]`.)*

---

## Track 4 — Wave 5 Spawning / Skill Backfill (P2, Conditional on `0.2`)

- [x] **4.1 Author or update `CANONICAL_SPECS` blueprints** in `src/harness/services/harness_spawner/blueprints.py` per the Track `0.2` decision (or mark `N/A — Prime-only` if `0.2` selects option (d)).
  *(Verified 2026-11-30: updated `src/harness/services/harness_spawner/_blueprint_catalog.py` within `HARD_MAX_BLUEPRINT_SKILLS = 6` — `harness-security-forensics` +`ai-red-teaming-architect` [6], `harness-arch-modernizer` +`deepen-architecture` [6], `harness-context-economizer` replaced `crafting-skills` with `context-anti-rot-sync` [6].)*
- [x] **4.2 Run two-phase `review` -> `run --materialize` and cold-walk verification** for any newly spawned or updated harnesses.
  *(Verified 2026-11-30: synced the 3 backfilled skill directories and sanitized cross-skill markdown links in `D:\GitHub\harnesses`, updated `AGENTS.md` and `README.md` across those 3 harnesses, refreshed `.harness/spawn_tree_digest.json` + `.spawns/registry.json`, and verified across all 21 harnesses [`drifted=0`, `icm_bad=0`, `broken_links_total=0`, `pytest_fail=0`]; Prime spawner/ICM/vault suite -> `51 passed in 191.62s`, scoped `ruff@0.11.0 format --check` -> `79 files already formatted`.)*

---

## Track 5 — Independent Verification Check

- [ ] **5.1 (Independent Check)** Separate check session verifies all commits across `Brain-Harness` and `harnesses`, `0` skill script drift, `0` pending proposals, `21/21` `IcmAuditor` `10/10` with non-empty `estimated_step_tokens`, `21/21` local harness `pytest`, and Prime CI green. *(Must remain unticked `[ ]` in the authoring or execution session.)*
