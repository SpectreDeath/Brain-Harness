"""Pure-stdlib Certified Metric Governance, Schema-Drift & `check-answerable` Pre-Flight Gate."""

from __future__ import annotations

import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature
from .io_guard import TargetFailure
from .opinions import from_evidence, gate_opinion

_TOKEN_RX = re.compile(r"[a-z][a-z0-9_]+")
_UNMAPPED_METRIC_PHRASES: tuple[str, ...] = (
    "return on ad spend",
    "ad spend",
    "roas",
    "customer acquisition cost",
    "cac",
    "ltv",
    "lifetime value",
    "churn rate",
    "gross margin",
    "net margin",
    "ebitda",
    "burn rate",
)


def _norm(text: str) -> str:
    return "_".join(text.strip().lower().replace("-", " ").replace("_", " ").split())


_EVIDENCE_STATES = frozenset({"observed", "computed", "modeled", "predicted", "recommended", "committed"})
_NUM_LIT_RX = re.compile(r"(?<![A-Za-z0-9_.])([+-]?\d+(?:,\d{3})*(?:\.\d+)?)(?![A-Za-z0-9_.])")
_JOIN_AGG_RX = re.compile(r"\b(?:SUM|COUNT|AVG)\s*\(", re.IGNORECASE)
_JOIN_KW_RX = re.compile(r"\bJOIN\b", re.IGNORECASE)
_TRUNC_CLAIM_RX = re.compile(r"\b(?:all|complete list|every|total across all|entire population|full ranking|top \d+)\b", re.IGNORECASE)
_COMMIT_CLAIM_RX = re.compile(r"\b(?:already executed|executed in production|committed|already approved|applied to production|completed mutation)\b", re.IGNORECASE)


def _extract_numeric_literals(text: str) -> list[float]:
    vals: list[float] = []
    for raw in _NUM_LIT_RX.findall(text or ""):
        try:
            vals.append(float(raw.replace(",", "")))
        except ValueError:
            continue
    return vals


def _to_float(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        s = val.strip().replace(",", "")
        try:
            return float(s)
        except ValueError:
            return None
    return None


def _is_close(a: float, b: float) -> bool:
    return abs(a - b) <= max(0.05, 0.015 * abs(b))


def verify_grounded_answer(
    answer_text: str,
    rows: list[dict[str, Any]],
    *,
    sql: str | None = None,
    truncated: bool = False,
    join_key_stats: list[dict[str, Any]] | None = None,
    evidence_state: str = "observed",
    question: str = "",
    source_label: str = "<verify_answer>",
) -> dict[str, Any]:
    """Post-execution grounding, join-fanout, truncation & epistemic-state verifier."""
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise TargetFailure("malformed", "'rows' must be a list of JSON objects", operation="verify_grounded_answer")
    state_norm = evidence_state.strip().lower()
    if state_norm not in _EVIDENCE_STATES:
        raise TargetFailure(
            "malformed",
            f"evidence_state must be one of {sorted(_EVIDENCE_STATES)}, got {evidence_state!r}",
            operation="verify_grounded_answer",
        )

    # Build numeric values pool directly present in rows + deterministic aggregates/ratios
    col_nums: dict[str, list[float]] = {}
    row_nums: list[float] = []
    for r in rows:
        for k, v in r.items():
            fv = _to_float(v)
            if fv is not None:
                col_nums.setdefault(str(k), []).append(fv)
                row_nums.append(fv)

    supported_pool: list[float] = [float(len(rows)), *row_nums]
    for vals in col_nums.values():
        s = sum(vals)
        supported_pool.extend([s, s / len(vals), min(vals), max(vals)])
        if len(vals) >= 2:
            for i in range(len(vals)):
                for j in range(i + 1, len(vals)):
                    a, b = vals[i], vals[j]
                    supported_pool.append(abs(a - b))
                    if abs(b) > 1e-9:
                        supported_pool.extend([a / b, (a / b) * 100.0])
                    if abs(a) > 1e-9:
                        supported_pool.extend([b / a, (b / a) * 100.0])
        if abs(s) > 1e-9:
            for a in vals:
                supported_pool.extend([a / s, (a / s) * 100.0])

    context_nums = _extract_numeric_literals(question) + _extract_numeric_literals(sql or "")
    cited_nums = _extract_numeric_literals(answer_text)
    ungrounded_numbers: list[float] = []
    grounded_numbers: list[float] = []

    if row_nums and cited_nums:
        for cval in cited_nums:
            is_small_int = abs(cval - round(cval)) < 1e-9 and 0 <= abs(cval) <= 10
            is_year = abs(cval - round(cval)) < 1e-9 and 1900 <= cval <= 2100
            in_context = any(_is_close(cval, ctx) for ctx in context_nums)
            in_rows_or_deriv = any(_is_close(cval, sup) for sup in supported_pool)
            if in_rows_or_deriv:
                grounded_numbers.append(cval)
            elif not (is_small_int or is_year or in_context):
                ungrounded_numbers.append(cval)

    fanout_risks: list[str] = []
    if sql and _JOIN_KW_RX.search(sql) and _JOIN_AGG_RX.search(sql):
        for stat in join_key_stats or []:
            if not isinstance(stat, dict):
                continue
            ratio = _to_float(stat.get("distinct_ratio"))
            if ratio is not None and ratio < 0.95:
                tbl = str(stat.get("table") or "table")
                col = str(stat.get("column") or "key")
                fanout_risks.append(f"{tbl}.{col} (distinct_ratio={ratio:.4f} < 0.95 under aggregate join)")

    truncation_overclaim = bool(truncated and _TRUNC_CLAIM_RX.search(answer_text or ""))
    constant_fallback = bool(not rows and sql and re.search(r"\bSELECT\b", sql, re.IGNORECASE) and not re.search(r"\bFROM\b", sql, re.IGNORECASE))
    epistemic_violation = bool(state_norm == "recommended" and _COMMIT_CLAIM_RX.search(answer_text or ""))

    violations: list[str] = []
    if ungrounded_numbers:
        violations.append(f"Answer cites figures unsupported by returned rows or derivations: {ungrounded_numbers}")
    if truncation_overclaim:
        violations.append("Answer asserts full population/ranking despite truncated=True")
    if constant_fallback:
        violations.append("Empty result paired with constant-only SELECT projection lacking a FROM table")
    if epistemic_violation:
        violations.append("Answer frames a 'recommended' finding as already executed/committed")

    if violations:
        verdict = "NEEDS_REVISION"
    elif fanout_risks:
        verdict = "FANOUT_RISK"
    else:
        verdict = "GROUNDED"

    r_ground = float(len(grounded_numbers)) + (1.0 if (rows and not ungrounded_numbers and not constant_fallback) else 0.0)
    s_ground = (
        float(len(ungrounded_numbers))
        + (1.0 if truncation_overclaim else 0.0)
        + (1.0 if epistemic_violation else 0.0)
        + (1.0 if constant_fallback else 0.0)
        + 0.5 * float(len(fanout_risks))
    )
    grounding_op = from_evidence(r_ground, s_ground, a=0.5, W=2.0, claim_type="answer_grounding")
    grounding_gate = gate_opinion(grounding_op, b_min=0.45, u_max=0.55, p_max=0.35)

    det_summary: list[str] = []
    if verdict != "GROUNDED" and rows:
        for row in rows[:10]:
            det_summary.append(", ".join(f"{k} = {v}" for k, v in row.items()))

    data = {
        "verdict": verdict,
        "grounded": verdict == "GROUNDED",
        "evidence_state": state_norm,
        "row_count": len(rows),
        "truncated": bool(truncated),
        "grounded_numbers": grounded_numbers,
        "ungrounded_numbers": ungrounded_numbers,
        "fanout_risks": fanout_risks,
        "truncation_overclaim": truncation_overclaim,
        "constant_fallback_without_table": constant_fallback,
        "epistemic_state_violation": epistemic_violation,
        "violations": violations,
        "deterministic_row_summary": det_summary,
        "opinion": grounding_op.to_dict(),
        "confidence_interval": grounding_op.to_dict()["interval"],
        "interval_gate": grounding_gate,
    }
    facets = {
        "answer_grounding": make_facet(
            "answer_grounding",
            data,
            coverage=CoverageDeclaration.partial(scope="facts", truncated=True) if truncated else CoverageDeclaration.complete("facts"),
            item_count=len(rows),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="answer_grounding_gate",
        facets=facets,
        signatures=[
            make_signature(
                "verify_answer",
                verdict,
                {"rows": len(rows), "ungrounded": len(ungrounded_numbers), "fanout": len(fanout_risks)},
            )
        ],
        source_mode="formal_reasoning",
    )


def _split_field_ref(ref: str) -> tuple[str | None, str]:
    cleaned = ref.strip()
    if "." in cleaned:
        src, fld = cleaned.split(".", 1)
        return src.strip(), fld.strip()
    return None, cleaned


def _check_field_drift(
    required_fields: list[str],
    observed_columns: dict[str, list[str]] | None,
) -> list[str]:
    if not observed_columns:
        return []
    obs_norm = {k.lower(): {c.lower() for c in cols} for k, cols in observed_columns.items()}
    all_cols = {c for cols in obs_norm.values() for c in cols}
    drifted: list[str] = []
    for ref in required_fields:
        src, col = _split_field_ref(str(ref))
        col_low = col.lower()
        if src is not None:
            src_cols = obs_norm.get(src.lower())
            if src_cols is None or col_low not in src_cols:
                drifted.append(str(ref))
        elif col_low not in all_cols:
            drifted.append(str(ref))
    return drifted


def audit_certified_ontology(
    ontology_spec: dict[str, Any],
    *,
    observed_columns: dict[str, list[str]] | None = None,
    source_label: str = "<semantic_ontology>",
) -> dict[str, Any]:
    """Validate Minimum Viable Ontology objects, links, metric owners, duplicates & schema drift."""
    if not isinstance(ontology_spec, dict):
        raise TargetFailure("malformed", "Ontology spec must be a JSON object", operation="audit_certified_ontology")

    objects = [str(o) for o in (ontology_spec.get("objects") or []) if str(o).strip()]
    links = [lk for lk in (ontology_spec.get("links") or []) if isinstance(lk, dict)]
    metrics = [m for m in (ontology_spec.get("certified_metrics") or []) if isinstance(m, dict)]

    violations: list[str] = []
    drifted_fields: list[str] = []
    owner_gaps: list[str] = []
    duplicate_conflicts: list[str] = []
    seen_defs: dict[str, str] = {}
    certified_terms: list[str] = []
    uncertified_terms: list[str] = []

    if not objects:
        violations.append("Minimum Viable Ontology requires at least one object in 'objects'")
    if not metrics:
        violations.append("Minimum Viable Ontology requires at least one entry in 'certified_metrics'")

    for lk in links:
        frm = str(lk.get("from") or "")
        to = str(lk.get("to") or "")
        rel = str(lk.get("relation") or "")
        if not frm or not to or not rel:
            violations.append(f"Link entry missing from/relation/to: {lk!r}")

    for idx, m in enumerate(metrics):
        term = str(m.get("term") or "").strip()
        definition = str(m.get("definition") or "").strip()
        owner = str(m.get("owner") or "").strip()
        source_of_truth = str(m.get("source_of_truth") or "").strip()
        status = str(m.get("status") or "certified").strip().lower()
        aliases = [str(a).strip() for a in (m.get("aliases") or []) if str(a).strip()]
        req_fields = [str(f).strip() for f in (m.get("required_fields") or []) if str(f).strip()]

        if not term:
            violations.append(f"certified_metrics[{idx}] missing 'term'")
            continue
        if not owner:
            owner_gaps.append(term)
            violations.append(f"Metric {term!r} missing required human 'owner'")
        if not definition:
            violations.append(f"Metric {term!r} missing 'definition'")
        if not source_of_truth:
            violations.append(f"Metric {term!r} missing 'source_of_truth'")

        if status == "certified" and owner and definition:
            certified_terms.append(term)
        else:
            uncertified_terms.append(term)

        norm_def = _norm(definition)
        for key in [_norm(term), *[_norm(a) for a in aliases]]:
            if key in seen_defs and seen_defs[key] != norm_def:
                duplicate_conflicts.append(key)
                violations.append(f"Conflicting definitions for normalized term/alias {key!r}")
            else:
                seen_defs[key] = norm_def

        field_drift = _check_field_drift(req_fields, observed_columns)
        if field_drift:
            drifted_fields.extend(field_drift)
            violations.append(f"Schema drift on {term!r}: missing fields {field_drift}")

    data = {
        "object_count": len(objects),
        "link_count": len(links),
        "metric_count": len(metrics),
        "certified_terms": certified_terms,
        "uncertified_terms": uncertified_terms,
        "owner_gaps": owner_gaps,
        "duplicate_conflicts": sorted(set(duplicate_conflicts)),
        "drifted_fields": sorted(set(drifted_fields)),
        "valid": len(violations) == 0,
        "violations": violations,
    }
    facets = {
        "certified_ontology": make_facet(
            "certified_ontology",
            data,
            coverage=CoverageDeclaration.complete("facts"),
            item_count=len(metrics),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="semantic_ontology_audit",
        facets=facets,
        signatures=[make_signature("semantic_ontology", "mvo_audit", {"valid": data["valid"], "metrics": len(metrics)})],
        source_mode="formal_reasoning",
    )


def check_answerable(
    question: str,
    ontology_spec: dict[str, Any],
    *,
    required_terms: list[str] | None = None,
    observed_columns: dict[str, list[str]] | None = None,
    source_label: str = "<check_answerable>",
    propose_action: str | None = None,
    caller: str = "ontology-agent",
    caller_permissions: list[str] | None = None,
    action_params: dict[str, Any] | None = None,
    three_way: bool = False,
) -> dict[str, Any]:
    """Verify every required/extracted concept in `question` maps to a certified, undrifted ontology term."""
    if not isinstance(ontology_spec, dict):
        raise TargetFailure("malformed", "Ontology spec must be a JSON object", operation="check_answerable")

    q_norm = _norm(question)
    q_space = " ".join(question.strip().lower().split())

    certified_by_phrase: dict[str, dict[str, Any]] = {}
    uncertified_by_phrase: dict[str, str] = {}
    for m in (ontology_spec.get("certified_metrics") or []):
        if not isinstance(m, dict):
            continue
        term = str(m.get("term") or "").strip()
        if not term:
            continue
        status = str(m.get("status") or "certified").strip().lower()
        owner = str(m.get("owner") or "").strip()
        phrases = [term.lower(), term.lower().replace("_", " ")]
        for al in (m.get("aliases") or []):
            s = str(al).strip().lower()
            if s:
                phrases.extend([s, s.replace("_", " ")])
        if status == "certified" and owner:
            for ph in set(phrases):
                certified_by_phrase[ph] = m
        else:
            for ph in set(phrases):
                uncertified_by_phrase[ph] = term

    object_names = {str(o).strip().lower(): str(o).strip() for o in (ontology_spec.get("objects") or []) if str(o).strip()}
    known_unmapped = list(_UNMAPPED_METRIC_PHRASES) + [
        str(u).strip().lower() for u in (ontology_spec.get("unmapped_metric_terms") or []) if str(u).strip()
    ]

    matched_certified_terms: list[str] = []
    matched_metrics: list[dict[str, Any]] = []
    uncertified_terms: list[str] = []
    missing_terms: list[str] = []
    drifted_fields: list[str] = []

    def _record_certified(m: dict[str, Any]) -> None:
        t = str(m["term"])
        if t not in matched_certified_terms:
            matched_certified_terms.append(t)
            matched_metrics.append(m)
            req_fields = [str(f) for f in (m.get("required_fields") or [])]
            drifted_fields.extend(_check_field_drift(req_fields, observed_columns))

    if required_terms:
        for rt in required_terms:
            key = rt.strip().lower()
            alt = key.replace("_", " ")
            if key in certified_by_phrase:
                _record_certified(certified_by_phrase[key])
            elif alt in certified_by_phrase:
                _record_certified(certified_by_phrase[alt])
            elif key in uncertified_by_phrase:
                uncertified_terms.append(uncertified_by_phrase[key])
            elif alt in uncertified_by_phrase:
                uncertified_terms.append(uncertified_by_phrase[alt])
            elif key in object_names:
                if object_names[key] not in matched_certified_terms:
                    matched_certified_terms.append(object_names[key])
            else:
                missing_terms.append(rt)

    # Scan question for certified phrases & uncertified terms
    for ph, m in sorted(certified_by_phrase.items(), key=lambda kv: -len(kv[0])):
        if ph in q_space or _norm(ph) in q_norm:
            _record_certified(m)

    for ph, t in uncertified_by_phrase.items():
        if (ph in q_space or _norm(ph) in q_norm) and t not in uncertified_terms:
            uncertified_terms.append(t)

    # Scan for snake_case identifiers in question that aren't backed by certified terms/objects
    all_obs_cols = {
        c.lower() for cols in (observed_columns or {}).values() for c in cols
    }
    for tok in _TOKEN_RX.findall(question.lower()):
        if "_" in tok:
            if (
                tok not in certified_by_phrase
                and tok not in uncertified_by_phrase
                and tok not in object_names
                and tok not in all_obs_cols
                and tok not in missing_terms
            ):
                missing_terms.append(tok)

    # Scan for known unmapped business-metric phrases unless explicitly covered by a certified phrase
    for phrase in known_unmapped:
        if phrase in q_space and phrase not in certified_by_phrase and phrase not in missing_terms:
            # Skip shorter sub-phrase if covered by a matched certified metric phrase
            if any(phrase in (m.get("term", "").lower().replace("_", " ")) for m in matched_metrics):
                continue
            missing_terms.append(phrase)

    drifted_unique = sorted(set(drifted_fields))
    uncert_unique = sorted(dict.fromkeys(uncertified_terms))
    missing_unique = sorted(dict.fromkeys(missing_terms))
    answerable = bool(matched_certified_terms) and not missing_unique and not uncert_unique and not drifted_unique

    blocker_count = len(uncert_unique) + len(missing_unique) + len(drifted_unique)
    r_ans = float(len(matched_certified_terms))
    # Concrete unmapped/drifted/uncertified blockers weigh 4x when zero certified matches exist -> upper <= 0.35 REFUSE,
    # while a single matched term without blockers stays UNCERTAIN (thin evidence [0.33, 1.0]).
    s_ans = float(blocker_count) * (4.0 if r_ans == 0.0 else 2.0)
    ans_op = from_evidence(r_ans, s_ans, a=0.5, W=2.0, claim_type="ontology_answerability")
    ans_gate = gate_opinion(ans_op, b_min=0.55, u_max=0.45, p_max=0.35)
    ans_op_dict = ans_op.to_dict()

    if three_way:
        if ans_gate["decision"] == "ALLOW" and answerable:
            verdict = "ANSWERABLE"
        elif ans_gate["decision"] == "REFUSE":
            verdict = "UNANSWERABLE_REFUSE"
        else:
            verdict = "UNCERTAIN_REVIEW"
    else:
        verdict = "ANSWERABLE" if answerable else "UNANSWERABLE_REFUSE"

    reasons: list[str] = []
    if not matched_certified_terms and not missing_unique and not uncert_unique:
        reasons.append("No certified ontology metric or object matched the question")
    if missing_unique:
        reasons.append(f"Unmapped metric/concept terms lack ontology backing: {missing_unique}")
    if uncert_unique:
        reasons.append(f"Referenced terms are uncertified or lack an owner: {uncert_unique}")
    if drifted_unique:
        reasons.append(f"Backing schema columns drifted/missing: {drifted_unique}")

    data = {
        "question": question,
        "answerable": answerable,
        "verdict": verdict,
        "interval_verdict": ans_gate["decision"],
        "answerability_opinion": ans_op_dict,
        "confidence_interval": ans_op_dict["interval"],
        "interval_gate": ans_gate,
        "matched_certified_terms": matched_certified_terms,
        "uncertified_terms": uncert_unique,
        "missing_terms": missing_unique,
        "drifted_fields": drifted_unique,
        "reasons": reasons,
    }
    if propose_action:
        data["action_proposal"] = {
            "schema": "ont_core.action_proposal/1",
            "action_id": str(propose_action),
            "caller": str(caller),
            "caller_permissions": [str(p) for p in (caller_permissions or [])],
            "params": dict(action_params or {}),
            "evidence_refs": [source_label],
            "answerable_verdict": verdict,
            "interval_verdict": ans_gate["decision"],
            "answerability_opinion": ans_op_dict,
        }
    facets = {
        "answerable_gate": make_facet(
            "answerable_gate",
            data,
            coverage=CoverageDeclaration.complete("facts"),
            item_count=len(matched_certified_terms),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="check_answerable_gate",
        facets=facets,
        signatures=[make_signature("check_answerable", verdict, {"matched": len(matched_certified_terms), "missing": len(missing_unique)})],
        source_mode="formal_reasoning",
    )
