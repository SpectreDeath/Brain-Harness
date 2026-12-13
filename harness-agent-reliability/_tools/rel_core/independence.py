"""Verifier independence, correlated-model anti-inflation & reproduction confirmation for ``rel_core``.

Grounded in Open Recursion's machine-checked verification & independence rules (VERIFY, IND, CONF, ARTIFACT).
"""

from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import TargetFailure

VALID_INDEPENDENCE_CLASSES = frozenset({
    "self",
    "same-provider",
    "cross-provider-model",
    "human-affiliated",
    "human-external",
    "external-institution",
    "unknown",
})
NON_MODEL_INDEPENDENCE = frozenset({"human-affiliated", "human-external", "external-institution"})
MODEL_ONLY_INDEPENDENCE = frozenset({"same-provider", "cross-provider-model"})
CONFIRMING_INDEPENDENCE = frozenset({"human-external", "external-institution"})
VALID_RESULT_STATUSES = frozenset({"reported", "reproduced", "independently-confirmed"})


def verify_independence_and_status(
    target_record: dict[str, Any],
    verifications: Sequence[dict[str, Any]],
    *,
    participants: Mapping[str, dict[str, Any]] | None = None,
    source_label: str = "<independence_audit>",
) -> dict[str, Any]:
    """Audit verifier independence, provider correlation, artifact hash consistency, and claimed status."""
    if not isinstance(target_record, dict):
        raise TargetFailure("malformed", "target_record must be a JSON object", operation="verify_independence_and_status")

    part_map = dict(participants or {})
    target_id = str(target_record.get("id") or "target-001")
    author = str(target_record.get("author") or (target_record.get("provenance") or {}).get("author") or "").strip()
    claimed_status = str(target_record.get("status") or "reported").strip().lower()
    if claimed_status not in VALID_RESULT_STATUSES:
        raise TargetFailure(
            "malformed",
            f"Unsupported claimed status {claimed_status!r}; expected one of {sorted(VALID_RESULT_STATUSES)}",
            operation="verify_independence_and_status",
        )

    violations: list[dict[str, str]] = []
    valid_reproductions: list[dict[str, Any]] = []
    correlated_providers: set[str] = set()

    # ARTIFACT rule: duplicate artifact paths must agree on sha256
    artifacts = target_record.get("artifacts") or (target_record.get("reproduction") or {}).get("artifacts") or []
    seen_hashes: dict[str, str] = {}
    for art in artifacts:
        if not isinstance(art, dict):
            continue
        apath = str(art.get("path") or "").strip()
        ahash = str(art.get("sha256") or "").strip()
        if apath and apath in seen_hashes and seen_hashes[apath] != ahash:
            violations.append({"code": "ARTIFACT", "message": f"Conflicting SHA-256 digests for artifact path {apath!r}"})
        elif apath:
            seen_hashes[apath] = ahash

    author_meta = part_map.get(author, {})
    author_kind = str(author_meta.get("kind") or "").lower()
    author_provider = str(author_meta.get("provider") or "").strip()

    for idx, ver in enumerate(verifications):
        if not isinstance(ver, dict):
            raise TargetFailure("malformed", f"verifications[{idx}] must be a JSON object", operation="verify_independence_and_status")
        verifier = str(ver.get("verifier") or "").strip()
        method = str(ver.get("method") or "review").strip().lower()
        outcome = str(ver.get("outcome") or "").strip().lower()
        ind_raw = ver.get("independence")
        ind_cls = str(ind_raw.get("class") if isinstance(ind_raw, dict) else (ind_raw or "unknown")).strip().lower()
        if ind_cls not in VALID_INDEPENDENCE_CLASSES:
            violations.append({"code": "IND", "message": f"Invalid independence class {ind_cls!r} for verifier {verifier!r}"})
            continue

        v_meta = part_map.get(verifier, {})
        v_kind = str(ver.get("verifier_kind") or v_meta.get("kind") or "").lower()
        v_provider = str(ver.get("provider") or v_meta.get("provider") or "").strip()

        # VERIFY rule: author cannot verify their own target
        is_self = bool(author and verifier and verifier == author)
        if is_self:
            violations.append({"code": "VERIFY", "message": f"Verifier {verifier!r} is the author of {target_id}"})
        elif ind_cls == "self":
            violations.append({"code": "IND", "message": f"Verifier {verifier!r} is not the author, so cannot claim 'self'"})

        # IND rules: model vs human class restrictions & provider consistency
        if v_kind == "model" and ind_cls in NON_MODEL_INDEPENDENCE:
            violations.append({"code": "IND", "message": f"Model verifier {verifier!r} cannot claim human/external class {ind_cls!r}"})
        if v_kind == "human" and ind_cls in MODEL_ONLY_INDEPENDENCE:
            violations.append({"code": "IND", "message": f"Human verifier {verifier!r} cannot claim model class {ind_cls!r}"})

        if v_kind == "model" and author_kind == "model" and v_provider and author_provider:
            same_prov = v_provider == author_provider
            if same_prov and ind_cls == "cross-provider-model":
                violations.append({"code": "IND", "message": f"{verifier!r} shares provider {v_provider!r} with {author!r}; must use 'same-provider'"})
            if not same_prov and ind_cls == "same-provider":
                violations.append({"code": "IND", "message": f"{verifier!r} ({v_provider}) and {author!r} ({author_provider}) differ in provider"})

        if v_kind == "model":
            correlated_providers.add(v_provider or f"model:{verifier}")

        if not is_self and method == "reproduction" and outcome == "confirms":
            valid_reproductions.append({"verifier": verifier, "independence": ind_cls, "kind": v_kind or "unknown"})

    has_confirming_human = any(r["independence"] in CONFIRMING_INDEPENDENCE for r in valid_reproductions)
    has_non_author_repro = len(valid_reproductions) > 0

    if has_confirming_human:
        max_supported_status = "independently-confirmed"
    elif has_non_author_repro:
        max_supported_status = "reproduced"
    else:
        max_supported_status = "reported"

    # CONF rule: claimed status cannot exceed what verified reproductions support
    if claimed_status == "reproduced" and not has_non_author_repro:
        violations.append({"code": "CONF", "message": "Status 'reproduced' requires at least one confirming non-author reproduction (reviews do not count)"})
    elif claimed_status == "independently-confirmed" and not has_confirming_human:
        violations.append({
            "code": "CONF",
            "message": "Status 'independently-confirmed' requires a reproduction by human-external or external-institution; model consensus is insufficient",
        })

    compliant = len(violations) == 0
    data = {
        "target_id": target_id,
        "author": author or None,
        "claimed_status": claimed_status,
        "max_supported_status": max_supported_status,
        "compliant": compliant,
        "verdict": "PASS" if compliant else "BLOCK",
        "verification_count": len(verifications),
        "non_author_reproduction_count": len(valid_reproductions),
        "independent_human_confirmation": has_confirming_human,
        "distinct_model_providers": len(correlated_providers),
        "violations": violations,
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="independence_audit",
        facets={"independence_audit": make_facet("independence_audit", data, coverage=CoverageDeclaration.complete("reliability"), item_count=len(verifications))},
        signatures=[make_signature("independence_audit", data["verdict"], {"max_status": max_supported_status, "violations": len(violations)})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(data, sort_keys=True)),
    )
