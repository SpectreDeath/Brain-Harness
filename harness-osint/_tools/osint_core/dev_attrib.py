"""Passive developer & package registry attribution (GitHub, PyPI, npm; offline + opt-in live)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

from .envelope import (
    CoverageDeclaration,
    build_envelope,
    make_artifact,
    make_facet,
    make_signature,
    make_source_provenance,
    sha256_hex,
)
from .io_guard import Budgets, TargetFailure, bounded_http_get, bounded_read_bytes

PLUGIN = "osint_core.dev_attrib"


def inspect_github_profile(
    target_or_path: str | Path,
    *,
    live: bool = False,
    include_events: bool = True,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Parse offline GitHub user/events JSON or query public GitHub REST API when ``live=True``."""
    b = budgets or Budgets()
    t_str = str(target_or_path).strip().lstrip("@")
    events_list: list[dict[str, Any]] = []

    if not live:
        p = Path(target_or_path)
        if p.exists() and p.is_file():
            raw = bounded_read_bytes(p, b.max_bytes, operation="github")
        elif t_str.startswith("{"):
            raw = t_str.encode("utf-8")
        else:
            raise TargetFailure("selection", f"Offline GitHub JSON {target_or_path!r} missing (pass --live to query api.github.com)", operation="github", path=p)
        prov = make_source_provenance(source_mode="offline_capture")
    else:
        url = f"https://api.github.com/users/{quote(t_str)}"
        resp = bounded_http_get(url, budgets=b, accept="application/vnd.github+json", operation="github-user")
        raw = resp["body"]
        prov = make_source_provenance(
            source_mode="cached" if resp.get("cached") else "live",
            source_url=resp["url"],
            fetched_at_utc=resp["fetched_at_utc"],
            ttl_seconds=b.cache_ttl_seconds,
        )
        if include_events:
            try:
                ev_resp = bounded_http_get(
                    f"https://api.github.com/users/{quote(t_str)}/events/public?per_page=30",
                    budgets=b,
                    accept="application/vnd.github+json",
                    operation="github-events",
                )
                parsed_ev = json.loads(ev_resp["body"].decode("utf-8", errors="replace"))
                if isinstance(parsed_ev, list):
                    events_list = [e for e in parsed_ev if isinstance(e, dict)]
            except (TargetFailure, json.JSONDecodeError):
                events_list = []

    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TargetFailure("malformed", f"invalid GitHub JSON: {exc}", operation="github", format="github-json") from exc
    if not isinstance(doc, dict):
        raise TargetFailure("malformed", "GitHub JSON must be an object", operation="github")

    user_obj = doc.get("user") if isinstance(doc.get("user"), dict) else doc
    if not events_list and isinstance(doc.get("events"), list):
        events_list = [e for e in doc["events"] if isinstance(e, dict)]

    commit_authors: list[dict[str, Any]] = []
    seen_ca: set[tuple[str, str]] = set()
    for ev in events_list[: b.max_records]:
        if ev.get("type") != "PushEvent":
            continue
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        for cm in payload.get("commits") or []:
            if not isinstance(cm, dict):
                continue
            auth = cm.get("author") if isinstance(cm.get("author"), dict) else {}
            cname = str(auth.get("name") or "")
            cemail = str(auth.get("email") or "").lower()
            if not (cname or cemail):
                continue
            key = (cname, cemail)
            if key not in seen_ca:
                seen_ca.add(key)
                is_noreply = "users.noreply.github.com" in cemail
                commit_authors.append({
                    "name": cname,
                    "email": cemail,
                    "is_github_noreply": is_noreply,
                    "repo": (ev.get("repo") or {}).get("name") if isinstance(ev.get("repo"), dict) else None,
                    "inferred": True,
                })

    login = user_obj.get("login")
    blog = str(user_obj.get("blog") or "").strip() or None
    blog_domain = urlparse(blog if blog and blog.startswith(("http://", "https://")) else f"https://{blog}").netloc.lower() if blog else None

    profile_data = {
        "login": login,
        "id": user_obj.get("id"),
        "type": user_obj.get("type"),
        "name": user_obj.get("name"),
        "company": user_obj.get("company"),
        "blog": blog,
        "blog_domain": blog_domain,
        "location": user_obj.get("location"),
        "email": user_obj.get("email"),
        "twitter_username": user_obj.get("twitter_username"),
        "public_repos": user_obj.get("public_repos"),
        "followers": user_obj.get("followers"),
        "created_at": user_obj.get("created_at"),
        "updated_at": user_obj.get("updated_at"),
        "commit_author_pivots": commit_authors,
    }
    facets = {
        "github_profile": make_facet("github_profile", profile_data, coverage=CoverageDeclaration.complete(scope="records"), item_count=1 if login else 0)
    }
    sigs: list[dict[str, Any]] = []
    if login:
        sigs.append(make_signature("github_login", str(login), {"name": str(user_obj.get("name") or "")}))
    for ca in commit_authors[:16]:
        if ca["email"]:
            sigs.append(make_signature("commit_email", ca["email"], {"inferred": True, "noreply": ca["is_github_noreply"]}))

    artifact = make_artifact(str(target_or_path), sha256_hex(raw), len(raw), "osint_github_profile", f"GitHub profile: {login or 'capture'}")
    return build_envelope(artifact=artifact, facets=facets, signatures=sigs, tool="dev_github_profile", plugin=PLUGIN, source_provenance=prov, budgets=b)


def inspect_package_registry(
    target_or_path: str | Path,
    *,
    ecosystem: str = "pypi",
    live: bool = False,
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Inspect PyPI or npm package metadata JSON for maintainer emails, orgs, and repository links."""
    b = budgets or Budgets()
    t_str = str(target_or_path).strip()
    eco = ecosystem.lower()
    if eco not in ("pypi", "npm"):
        raise TargetFailure("selection", f"Unsupported registry ecosystem {ecosystem!r}; expected pypi or npm", operation="pkg-registry")

    if not live:
        p = Path(target_or_path)
        if not p.exists() or not p.is_file():
            raise TargetFailure("selection", f"Offline {eco} JSON {target_or_path!r} missing (pass --live to query registry)", operation="pkg-registry", path=p)
        raw = bounded_read_bytes(p, b.max_bytes, operation="pkg-registry")
        prov = make_source_provenance(source_mode="offline_capture")
    else:
        url = f"https://pypi.org/pypi/{quote(t_str)}/json" if eco == "pypi" else f"https://registry.npmjs.org/{quote(t_str, safe='@/')}"
        resp = bounded_http_get(url, budgets=b, operation="pkg-registry")
        raw = resp["body"]
        prov = make_source_provenance(
            source_mode="cached" if resp.get("cached") else "live",
            source_url=resp["url"],
            fetched_at_utc=resp["fetched_at_utc"],
            ttl_seconds=b.cache_ttl_seconds,
        )

    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TargetFailure("malformed", f"invalid registry JSON: {exc}", operation="pkg-registry") from exc
    if not isinstance(doc, dict):
        raise TargetFailure("malformed", "Registry payload must be a JSON object", operation="pkg-registry")

    # Auto-detect npm vs pypi cleanly when reading offline files
    if "dist-tags" in doc or ("versions" in doc and "info" not in doc):
        eco = "npm"
    elif "info" in doc:
        eco = "pypi"

    maintainers: list[dict[str, Any]] = []
    project_urls: dict[str, str] = {}
    if eco == "pypi":
        info = doc.get("info") if isinstance(doc.get("info"), dict) else {}
        pkg_name = info.get("name")
        latest_ver = info.get("version")
        if info.get("author") or info.get("author_email"):
            maintainers.append({"role": "author", "name": info.get("author"), "email": info.get("author_email")})
        if info.get("maintainer") or info.get("maintainer_email"):
            maintainers.append({"role": "maintainer", "name": info.get("maintainer"), "email": info.get("maintainer_email")})
        if isinstance(info.get("project_urls"), dict):
            project_urls = {str(k): str(v) for k, v in info["project_urls"].items() if v}
        if info.get("home_page"):
            project_urls.setdefault("Homepage", str(info["home_page"]))
    else:
        pkg_name = doc.get("name")
        latest_ver = (doc.get("dist-tags") or {}).get("latest") if isinstance(doc.get("dist-tags"), dict) else None
        for m in doc.get("maintainers") or []:
            if isinstance(m, dict):
                maintainers.append({"role": "maintainer", "name": m.get("name"), "email": m.get("email")})
        auth = doc.get("author")
        if isinstance(auth, dict):
            maintainers.append({"role": "author", "name": auth.get("name"), "email": auth.get("email")})
        repo = doc.get("repository")
        if isinstance(repo, dict) and repo.get("url"):
            project_urls["Repository"] = str(repo["url"])
        if doc.get("homepage"):
            project_urls["Homepage"] = str(doc["homepage"])

    emails = sorted({str(m["email"]).lower() for m in maintainers if m.get("email") and "@" in str(m["email"])})
    data = {
        "ecosystem": eco,
        "name": pkg_name,
        "latest_version": latest_ver,
        "maintainers": maintainers,
        "emails": emails,
        "project_urls": project_urls,
    }
    facets = {"package_registry": make_facet("package_registry", data, coverage=CoverageDeclaration.complete(scope="records"), item_count=len(maintainers) + len(project_urls))}
    sigs = [make_signature("pkg_maintainer_email", e, {"ecosystem": eco}) for e in emails[:16]]
    artifact = make_artifact(str(target_or_path), sha256_hex(raw), len(raw), f"osint_registry_{eco}", f"{eco} package: {pkg_name or 'capture'}")
    return build_envelope(artifact=artifact, facets=facets, signatures=sigs, tool="dev_package_registry", plugin=PLUGIN, source_provenance=prov, budgets=b)
