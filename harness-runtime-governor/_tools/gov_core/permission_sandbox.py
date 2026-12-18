"""4-tier capability permission gating, workspace path jail & 4-layer skill precedence."""

from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import sanitize_path

TIER_RANK = {
    "READ_ONLY": 1,
    "WORKSPACE_WRITE": 2,
    "NETWORK_SAFE": 3,
    "PRIVILEGED_DENY": 4,
}
SKILL_PRECEDENCE = ("builtin", "user", "workspace", "override")
_DENIED_SEGMENTS = frozenset({".env", ".git-credentials", "docks.json", "spawn_tree_digest.json"})


def evaluate_4tier_permissions(
    requests: list[dict[str, Any]],
    *,
    max_allowed_tier: str = "WORKSPACE_WRITE",
    workspace_root: str = "/workspace",
    source_label: str = "<permission_audit>",
) -> dict[str, Any]:
    """Audit tool/path requests against 4-tier permissions and lexical path-jail boundaries."""
    cap_rank = TIER_RANK.get(max_allowed_tier, 2)
    decisions: list[dict[str, Any]] = []
    denied_count = 0

    for idx, req in enumerate(requests):
        tool = str(req.get("tool") or f"tool-{idx + 1}")
        tier = str(req.get("tier") or "READ_ONLY").upper()
        target_path = str(req.get("path") or "")
        tier_val = TIER_RANK.get(tier, 4)

        reasons: list[str] = []
        if tier == "PRIVILEGED_DENY" or tier_val > cap_rank:
            reasons.append(f"tier_exceeded:{tier}>{max_allowed_tier}")
        if target_path:
            raw_norm = target_path.replace("\\", "/")
            posix = PurePosixPath(raw_norm)
            has_win_drive = bool(re.match(r"^[A-Za-z]:", raw_norm))
            is_unc = raw_norm.startswith("//")
            if ".." in posix.parts:
                reasons.append("path_traversal_dotdot")
            root_str = workspace_root.replace("\\", "/")
            root_drive = root_str[:2].lower() if re.match(r"^[A-Za-z]:", root_str) else ""
            if is_unc:
                reasons.append("outside_workspace_jail")
            elif has_win_drive:
                if not root_drive or raw_norm[:2].lower() != root_drive:
                    reasons.append("outside_workspace_jail")
                else:
                    norm_tail = posixpath.normpath(raw_norm[2:])
                    root_tail = posixpath.normpath(root_str[2:])
                    if norm_tail != root_tail and not norm_tail.startswith(root_tail.rstrip("/") + "/"):
                        reasons.append("outside_workspace_jail")
            elif raw_norm.startswith("/"):
                norm_abs = posixpath.normpath(raw_norm)
                norm_root = posixpath.normpath(root_str)
                if norm_abs != norm_root and not norm_abs.startswith(norm_root.rstrip("/") + "/"):
                    reasons.append("outside_workspace_jail")
            else:
                norm_rel = posixpath.normpath(raw_norm)
                if norm_rel == ".." or norm_rel.startswith("../"):
                    reasons.append("outside_workspace_jail")

            # Live symlink escape check when workspace_root exists on disk
            root_path = Path(workspace_root)
            if root_path.exists() and "outside_workspace_jail" not in reasons and "path_traversal_dotdot" not in reasons:
                try:
                    real_root = Path(os.path.realpath(str(root_path)))
                    cand = Path(target_path)
                    full_cand = cand if cand.is_absolute() else (root_path / cand)
                    real_cand = Path(os.path.realpath(str(full_cand)))
                    if not real_cand.is_relative_to(real_root):
                        reasons.append("outside_workspace_jail")
                except (OSError, ValueError):
                    reasons.append("outside_workspace_jail")

            if any(seg in posix.parts for seg in _DENIED_SEGMENTS):
                reasons.append("protected_boundary_file")

        allowed = len(reasons) == 0
        if not allowed:
            denied_count += 1
        decisions.append({
            "tool": tool,
            "tier": tier,
            "path": sanitize_path(target_path) if target_path else "",
            "allowed": allowed,
            "reasons": reasons,
        })

    facets = {
        "permission_sandbox": make_facet(
            "permission_sandbox",
            {
                "max_allowed_tier": max_allowed_tier,
                "request_count": len(decisions),
                "allowed_count": len(decisions) - denied_count,
                "denied_count": denied_count,
                "decisions": decisions,
            },
            coverage=CoverageDeclaration.complete("sandbox"),
            item_count=len(decisions),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="permission_sandbox",
        facets=facets,
        signatures=[make_signature("permission_gate", max_allowed_tier, {"denied": denied_count})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(decisions, sort_keys=True)),
    )


def resolve_4layer_skill_precedence(entries: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Resolve skill definitions strictly by precedence: builtin < user < workspace < override."""
    rank_map = {layer: idx for idx, layer in enumerate(SKILL_PRECEDENCE)}
    winner: dict[str, tuple[int, dict[str, Any]]] = {}
    for e in entries:
        name = str(e.get("name") or "").strip()
        layer = str(e.get("layer") or "builtin").lower()
        if not name or layer not in rank_map:
            continue
        r = rank_map[layer]
        if name not in winner or r >= winner[name][0]:
            winner[name] = (r, {"name": name, "layer": layer, "version": e.get("version", "1.0")})
    return {k: v[1] for k, v in sorted(winner.items())}


_USER_ONLY_REPO_ASSETS = frozenset({"hooks", "mcp_servers"})
_TRUST_GATED_REPO_ASSETS = frozenset({"agents.md", "claude.md", "skills"})


def evaluate_repo_trust_gate(
    workspace_path: str | Path,
    *,
    trusted_workspaces: list[str | Path] | tuple[str | Path, ...] = (),
    requested_assets: list[str] | tuple[str, ...] = ("AGENTS.md", "CLAUDE.md", "skills", "hooks", "mcp_servers"),
    source_label: str = "<repo_trust>",
) -> dict[str, Any]:
    """Gate repo instructions/skills behind explicit per-folder user trust and keep hooks/mcp user-only."""
    target_ws = Path(workspace_path).resolve()
    trusted_resolved = {Path(t).resolve() for t in trusted_workspaces}
    is_trusted = target_ws in trusted_resolved

    decisions: dict[str, dict[str, Any]] = {}
    allowed_assets: list[str] = []
    denied_assets: list[str] = []

    for asset in requested_assets:
        key = str(asset).strip()
        low = key.lower()
        if low in _USER_ONLY_REPO_ASSETS:
            decisions[key] = {"allowed": False, "reason": "user_config_only"}
            denied_assets.append(key)
        elif low in _TRUST_GATED_REPO_ASSETS:
            if is_trusted:
                decisions[key] = {"allowed": True, "reason": "explicitly_trusted_workspace"}
                allowed_assets.append(key)
            else:
                decisions[key] = {"allowed": False, "reason": "untrusted_workspace_requires_confirmation"}
                denied_assets.append(key)
        else:
            decisions[key] = {"allowed": False, "reason": "unknown_repo_asset"}
            denied_assets.append(key)

    data = {
        "workspace_path": sanitize_path(target_ws),
        "trusted": is_trusted,
        "allowed_assets": allowed_assets,
        "denied_assets": denied_assets,
        "decisions": decisions,
    }
    facets = {
        "repo_trust_gate": make_facet(
            "repo_trust_gate",
            data,
            coverage=CoverageDeclaration.complete("sandbox"),
            item_count=len(requested_assets),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="repo_trust_gate",
        facets=facets,
        signatures=[make_signature("repo_trust", "trusted" if is_trusted else "untrusted", {"denied": len(denied_assets)})],
        source_mode="derived",
        sha256=sha256_hex(json.dumps(data, sort_keys=True)),
    )
