# Prime `Brain Harness` Backport Specification

> **Boundary Notice:** Do **not** modify `D:\GitHub\projects\Brain Harness` from `d:\GitHub\harnesses`. Apply these patches inside a dedicated `Brain Harness` workspace session.

This handoff captures the concrete reliability, verification, and safety improvements discovered and proven in `d:\GitHub\harnesses` across Rounds 1–3 so future spawned harnesses inherit them automatically from the Prime spawner.

---

## 1. Full-Body `bundle/2` Checksum Convention in Spawner Pipeline Templates

**Why:** `_compose/ports.py` (`_validate_bundle(..., deep_verify=True)`) verifies any `<prefix>b:<sha256>` bundle by hashing the complete serialized dictionary minus `bundle_id`:

```python
expected_bid = f"{prefix}:{sha256_hex(canonical_json({k: v for k, v in obj.items() if k != 'bundle_id'}))}"
```

In `d:\GitHub\harnesses`, newly spawned templates (`portal_core/pipeline.py`, `mlops_core/pipeline.py`, `iface_core/pipeline.py`) originally hashed only `{"harness": ..., "envelopes": ...}`, which passed unit tests for `verify_bundle` cleanly but failed cross-harness composition whenever `_compose/dag_runner.py` extracted `bundle` on `bundle/2`.

### Required Spawner Template Fix

1. **In generated `<core_pkg>/pipeline.py` (`run_pipeline`):**
   Build `bundle_body` without `bundle_id`, compute the SHA-256 over `bundle_body`, and merge `bundle_id`:
   ```python
   bundle_body = {
       "schema": f"{core_pkg}.bundle/2",
       "evidence_format": 2,
       "harness": harness_name,
       "case_id": case_id,
       "created_at_utc": utc_now_iso(),
       "envelope_count": len(envelopes),
       "envelopes": envelopes,
   }
   bundle_id = f"{prefix}b:" + sha256_hex(canonical_json(bundle_body))
   bundle = {**bundle_body, "bundle_id": bundle_id}
   ```
2. **In generated `<core_pkg>/pipeline.py` (`verify_bundle`):**
   ```python
   def verify_bundle(payload: dict[str, Any]) -> dict[str, Any]:
       expected = f"{prefix}b:" + sha256_hex(
           canonical_json({k: v for k, v in payload.items() if k != "bundle_id"})
       )
       bid = payload.get("bundle_id", "")
       if bid != expected:
           raise TargetFailure("integrity", f"Bundle checksum mismatch: {bid} != {expected}", operation="inspect_bundle")
       return {"valid": True, "bundle_id": bid, "envelope_count": len(payload.get("envelopes") or [])}
   ```

---

## 2. Explicit `encoding="utf-8"` on Generated Subprocess Runners & Tests

**Why:** On `windows-latest` Python 3.11 CI, `subprocess.run(..., capture_output=True, text=True)` defaults to `cp1252`, corrupting UTF-8 unit symbols (`Ω`, `µ`) emitted by analytical engines and breaking deterministic checksums across platforms.

### Required Spawner Test & CLI Template Rule
- Always pass `encoding="utf-8"` whenever `text=True` is set on `subprocess.run(...)` in spawned `tests/test_*_core.py`, `tests/test_skills_smoke.py`, and spawner verification utilities.

---

## 3. Reusable Pre-Flight Semantic & Kinetic Action Gate Modules

Bake these two proven pure-stdlib patterns from `d:\GitHub\harnesses` into Prime's harness scaffolding catalog:

1. **Semantic Answerability & Certified Metric Drift Gate (`ont_core/semantic_gate.py`):**
   - `check_answerable(question, ontology_spec, *, required_terms=None, propose_action=None, caller_permissions=None)`
   - Emits `ANSWERABLE` vs `UNANSWERABLE_REFUSE` with `missing_terms` and `drifted_fields` **before** SQL/graph execution or downstream kinetic action proposals.
   - Blocks downstream actions automatically via upstream `action_proposal/1` refusal propagation (`UNANSWERABLE_REFUSE` → `DENY`).
2. **Tiered Kinetic Action Gate (`portal_core/kinetic_actions.py`):**
   - Evaluates calls against a declarative action catalog (`ALLOW`, `ALLOW_WITH_UNDO`, `REQUIRE_HUMAN_APPROVAL`, `DENY`), enforcing caller scopes, numeric thresholds, and unknown-action rejection.
   - Pairs directly with `_compose/approval_store.py` (`ApprovalStore`) for operator sign-off in `ALLOW_APPROVED` / `DENY` audit chains.

---

## 4. Fleet Spawner Post-Materialization Check

Add an automated deep verification gate after `materialize_spawn_as_dock` in `Brain Harness`:
- Execute the generated harness's `run-pipeline <default_manifest> --detail complete` subprocess with `encoding="utf-8"`.
- Parse `stdout` JSON and assert full-body `bundle/2` checksum alignment and `ev:<sha256>` envelope checksum validity on every envelope in `bundle["envelopes"]`.

---

## 5. Prime CARD-gate scoping (from the 2026-12-04 gaps plan)

Source: `Reverse-engineering and OSInt harness gaps plan-2026-12-04-EST.md`. The Prime-side facts below come from that plan and could not be verified from this workspace. The local evidence is marked as such.

1. **Scope `_check_card_requires` to bundlable skills.** The plan says the gate in `src/harness/services/harness_spawner/_doc_templates.py` (mirrored in `doc_bundle.py:259`) treats every quoted `Requires:` value as a skill name. Values that can never be bundled make trees fail: `harness.services.paperless_ngx`, `brain_bridge`, `orca_bridge`, `garf_reporting_pipeline`, `bigquery_augmented_analytics`, `agent_reach`, `service.skill_knowledge_graph`.
   - Rule: the gate checks only names that exist as skills in Prime. Service, bridge, and module references go in a separate CARD field the gate ignores.
   - Add one test: a CARD with a service reference in the ignored field passes; a CARD naming a missing Prime skill still fails.
2. **Re-materialize the audit script, and record its version.** The plan reported an older `_tools/audit_docs.py` in reverse-engineering that passed trees the gate failed.
   - Local evidence (this repo, measured 2026-12-12): all 26 copies of `_tools/audit_docs.py` contain `_check_card_requires`, but they are not identical: 22 share one hash, `harness-ml-ops` / `harness-portal-hub` / `harness-interface-studio` share a second (extended `VALID_PORTS`), and `harness-electronics-lab` has a third.
   - Proposal: have the spawner write one canonical `audit_docs.py` that reads the valid port list from one place, so a port change does not require editing several copies.
3. **How this repo passes the strict audit today.** The OSInt CARDs declare "none (self-contained)" for the old `agent_reach` and `service.skill_knowledge_graph` dependencies, and reverse-engineering bundles `crafting-skills` and `epistemic-isnad-audit`. This is a local workaround, not the scoping fix above.

## 6. Reverse-engineering skill scripts need matching Prime services

Measured 2026-12-12 against the Prime checkout at `D:\GitHub\projects\Brain Harness` (branch `spawned-harnesses`, commit `74b6126`):

- `rol_engine.py` imports `harness.services.reconstruction_obligation` and `facet_engine.py` imports `harness.services.differential_facet`. Neither module exists in that checkout's `src/harness/services/`, so both CLIs fail on import.
- `rea_toolkit_engine.py inspect` fails with a `TypeError` (a `None` path).
- 10 of the 120 tests in `harness-reverse-engineering/tests` fail for these reasons (`test_engines_golden.py`, `test_package_release_audit.py`, `test_re_triage.py`, `test_rol_v2_and_governance.py`, `test_skills_smoke.py`). The other 110 pass, and `binary_forensics.py inspect` runs.
- CI does not catch this: the "Standalone Core Tests" job runs only `tests/test_*_core.py` per harness, which for reverse-engineering is `test_re_core.py`.

Open question for the Prime session: do these services exist at the lineage commit (`c1fa37b`) recorded in the RE README? If they do, either point the spawned harness at that Prime version or vendor the services into the tree so the documented stage commands run standalone. If they do not, the stage contracts and `USE_CASES.md` Scenario 2 describe commands that cannot run outside a full Prime install, and the README should say so.
