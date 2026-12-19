"""Cross-harness Knowledge Graph triple ingestion (OSINT, RE, GIS & tabular CSV/JSONL)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .envelope import (
    CoverageDeclaration,
    make_envelope,
    make_facet,
    make_signature,
    sha256_hex,
)
from .io_guard import Budgets, TargetFailure, bounded_read_csv, bounded_read_json, bounded_read_text, sanitize_path

SUPPORTED_KG_SCHEMAS = frozenset({
    "osint_core.kg_triples/1",
    "re_core.kg_triples/1",
    "gis_core.kg_triples/1",
    "sec_core.kg_triples/1",
    "kg_core.kg_triples/1",
})


def _normalize_triple(
    raw: dict[str, Any],
    *,
    source_schema: str,
    default_provenance: str,
) -> dict[str, Any] | None:
    subj = str(raw.get("subject") or raw.get("s") or "").strip()
    pred = str(raw.get("predicate") or raw.get("p") or "").strip()
    obj = str(raw.get("object") or raw.get("o") or "").strip()
    if not subj or not pred or not obj:
        return None
    raw_provs = raw.get("provenances")
    if isinstance(raw_provs, list) and raw_provs:
        provs = sorted({str(p).strip() for p in raw_provs if str(p).strip()})
    else:
        provs = []
    if not provs:
        single_prov = str(raw.get("provenance") or raw.get("source") or default_provenance).strip()
        provs = [single_prov or default_provenance]
    prov = ", ".join(provs)
    raw_schemas = raw.get("source_schemas")
    if isinstance(raw_schemas, list) and raw_schemas:
        source_schemas = sorted({str(s).strip() for s in raw_schemas if str(s).strip()})
    else:
        source_schemas = [str(raw.get("source_schema") or source_schema)]
    inferred = bool(raw.get("inferred", False))
    raw_op = raw.get("opinion")
    conf_raw = raw.get("confidence")
    if conf_raw is not None:
        confidence = float(conf_raw)
    elif isinstance(raw_op, dict) and "projected_p" in raw_op:
        confidence = float(raw_op["projected_p"])
    else:
        confidence = 0.5
    confidence = max(0.0, min(1.0, confidence))
    boundary_layer = str(
        raw.get("boundary_layer")
        or ("DERIVED_HYPOTHESIS" if inferred else "PRIMARY_FACT")
    )
    if inferred and boundary_layer == "PRIMARY_FACT":
        boundary_layer = "DERIVED_HYPOTHESIS"
    norm: dict[str, Any] = {
        "subject": subj,
        "predicate": pred,
        "object": obj,
        "provenance": prov,
        "provenances": provs,
        "inferred": inferred,
        "boundary_layer": boundary_layer,
        "confidence": round(confidence, 4),
        "source_schema": source_schemas[0],
        "source_schemas": source_schemas,
        "valid_from": raw.get("valid_from") or raw.get("valid_at"),
        "valid_to": raw.get("valid_to") or raw.get("invalid_at"),
    }
    if isinstance(raw_op, dict) and {"b", "d", "u"}.issubset(raw_op.keys()):
        norm["opinion"] = dict(raw_op)
    if raw.get("independent_source_count") is not None:
        norm["independent_source_count"] = max(1, int(raw["independent_source_count"]))
    if "corroborated" in raw:
        norm["corroborated"] = bool(raw["corroborated"])
    return norm


def parse_triples_payload(
    payload: Any,
    *,
    source_label: str = "<memory>",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Normalize a cross-harness triple payload (OSINT, RE, GIS, or list of dicts)."""
    b = budgets or Budgets()
    source_schema = "generic.triples/1"
    default_prov = f"src:{sanitize_path(source_label)}"

    if isinstance(payload, dict):
        schema = str(payload.get("schema") or "")
        if schema and schema in SUPPORTED_KG_SCHEMAS:
            source_schema = schema
        elif schema and schema.endswith("kg_triples/1"):
            source_schema = schema
        raw_list = payload.get("triples")
        if raw_list is None and "edges" in payload:
            raw_list = payload["edges"]
        if not isinstance(raw_list, list):
            raise TargetFailure(
                "malformed",
                f"Expected 'triples' list in payload {sanitize_path(source_label)}",
                operation="parse_triples_payload",
                path=source_label,
                format="json",
            )
        if payload.get("subject"):
            default_prov = str(payload["subject"])
    elif isinstance(payload, list):
        raw_list = payload
    else:
        raise TargetFailure(
            "unsupported",
            f"Unsupported triples payload type {type(payload).__name__}",
            operation="parse_triples_payload",
            path=source_label,
        )

    triples: list[dict[str, Any]] = []
    omitted = 0
    seen: set[tuple[str, str, str, str, bool]] = set()
    for item in raw_list:
        if not isinstance(item, dict):
            omitted += 1
            continue
        norm = _normalize_triple(item, source_schema=source_schema, default_provenance=default_prov)
        if norm is None:
            omitted += 1
            continue
        if len(triples) >= b.max_triples:
            omitted += 1
            continue
        key = (norm["subject"], norm["predicate"], norm["object"], norm["provenance"], norm["inferred"])
        if key not in seen:
            seen.add(key)
            triples.append(norm)

    observed_count = sum(1 for t in triples if not t["inferred"])
    inferred_count = sum(1 for t in triples if t["inferred"])
    predicates = sorted({t["predicate"] for t in triples})
    entities = sorted({t["subject"] for t in triples} | {t["object"] for t in triples})

    cov = CoverageDeclaration.partial(omitted_count=omitted, scope="triples") if omitted else CoverageDeclaration.complete("triples")
    facets = {
        "normalized_triples": make_facet(
            "normalized_triples",
            {
                "source_schema": source_schema,
                "triple_count": len(triples),
                "observed_count": observed_count,
                "inferred_count": inferred_count,
                "entity_count": len(entities),
                "predicate_count": len(predicates),
                "predicates": predicates,
                "triples": triples,
            },
            coverage=cov,
            item_count=len(triples),
        ),
        "epistemic_boundary": make_facet(
            "epistemic_boundary",
            {
                "observed_preserved": True,
                "inferred_separated": True,
                "inferred_ratio": round(inferred_count / len(triples), 4) if triples else 0.0,
            },
            coverage=cov,
            item_count=len(triples),
        ),
    }
    sigs = [make_signature("kg_schema", source_schema, {"triple_count": len(triples)})]
    return make_envelope(
        target_path=source_label,
        detected_kind="kg_triples",
        facets=facets,
        signatures=sigs,
        source_mode="offline_capture",
        source_schemas=[source_schema],
        sha256=sha256_hex(json.dumps(raw_list, sort_keys=True, default=str)),
    )


def ingest_triples_file(path: str | Path, budgets: Budgets | None = None) -> dict[str, Any]:
    """Load triples from a JSON, JSONL, or CSV file into a canonical ``kg_core.envelope/1``."""
    b = budgets or Budgets()
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix == ".csv":
        headers, rows, truncated = bounded_read_csv(p, b, operation="ingest_triples_csv")
        lower_map = {h.lower(): h for h in headers}
        s_col = lower_map.get("subject") or lower_map.get("s") or lower_map.get("source")
        p_col = lower_map.get("predicate") or lower_map.get("p") or lower_map.get("relation")
        o_col = lower_map.get("object") or lower_map.get("o") or lower_map.get("target")
        if not (s_col and p_col and o_col):
            raise TargetFailure(
                "malformed",
                f"CSV missing subject/predicate/object columns: {headers}",
                operation="ingest_triples_csv",
                path=p,
                format="csv",
            )
        items = [
            {
                "subject": r[s_col],
                "predicate": r[p_col],
                "object": r[o_col],
                "provenance": r.get(lower_map.get("provenance", ""), f"csv:{p.name}"),
                "inferred": str(r.get(lower_map.get("inferred", ""), "")).lower() in ("true", "1", "yes"),
                "valid_from": r.get(lower_map.get("valid_from", "")) or None,
                "valid_to": r.get(lower_map.get("valid_to", "")) or None,
            }
            for r in rows
        ]
        env = parse_triples_payload({"schema": "kg_core.kg_triples/1", "triples": items}, source_label=str(p), budgets=b)
        if truncated:
            env["limitations"].append(f"CSV rows truncated at max_rows={b.max_rows}")
        return env

    if suffix == ".jsonl":
        text = bounded_read_text(p, b.max_bytes, operation="ingest_triples_jsonl")
        items = []
        for idx, line in enumerate(text.splitlines(), 1):
            clean = line.strip()
            if not clean:
                continue
            try:
                obj = json.loads(clean)
            except json.JSONDecodeError as exc:
                raise TargetFailure("malformed", f"Invalid JSONL line {idx}: {exc}", operation="ingest_triples_jsonl", path=p, format="jsonl") from exc
            if isinstance(obj, dict):
                items.append(obj)
        return parse_triples_payload({"schema": "kg_core.kg_triples/1", "triples": items}, source_label=str(p), budgets=b)

    payload = bounded_read_json(p, b.max_bytes, operation="ingest_triples_json")
    return parse_triples_payload(payload, source_label=str(p), budgets=b)
