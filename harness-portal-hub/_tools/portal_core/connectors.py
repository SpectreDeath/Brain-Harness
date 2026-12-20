"""Pure-stdlib Portal-Hub data connectors: local/synced storage, read-only SQLite, and external DB/silo audits."""

from __future__ import annotations

import csv
import fnmatch
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

from .envelope import make_envelope
from .io_guard import TargetFailure

_SECRET_URI_RX = re.compile(r"([a-zA-Z0-9+.-]+://[^:/@\s]+:)([^@\s]+)(@)")
_SECRET_QUERY_RX = re.compile(
    r"((?:^|[?&#;\s])(?:api[_-]?key|x-api-key|access[_-]?token|id[_-]?token|refresh[_-]?token|token|secret|client[_-]?secret|password|passwd|pwd|auth|authorization|session(?:[_-]?id)?|cookie|jwt|sig|sas)=)([^&#\s'\"]+)",
    re.IGNORECASE,
)
_SECRET_BEARER_RX = re.compile(r"(\bBearer\s+)([A-Za-z0-9._~+/=-]{6,})", re.IGNORECASE)
_SECRET_JWT_RX = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{6,}\b")
_SECRET_JSON_RX = re.compile(
    r'("(?:password|passwd|pwd|secret|client[_-]?secret|token|access[_-]?token|api[_-]?key|access[_-]?key|auth|authorization|cookie|session[_-]?id|private[_-]?key|jwt)"\s*:\s*")([^"]+)(")',
    re.IGNORECASE,
)
_SECRET_TOKEN_RX = re.compile(r"(?:sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16})")
_SAFE_CORR_RX = re.compile(r"^[A-Za-z0-9._:/-]{1,128}$")

_MUTATING_SQL_RX = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|TRUNCATE|ATTACH|DETACH|VACUUM|REINDEX|BEGIN|COMMIT|ROLLBACK)\b",
    re.IGNORECASE,
)

SUPPORTED_CONNECTOR_KINDS = frozenset({
    "local_fs",
    "sqlite",
    "postgres",
    "mysql",
    "duckdb",
    "bigquery",
    "snowflake",
    "mongodb",
    "s3",
    "gcs",
    "azure_blob",
    "gdrive",
    "sharepoint",
    "dropbox",
    "http_api",
    "graphql",
    "kafka",
    "redis",
    "vector_db",
})

OPTIONAL_DRIVER_MODULES: dict[str, str | None] = {
    "local_fs": None,
    "sqlite": "sqlite3",
    "postgres": "psycopg",
    "mysql": "pymysql",
    "duckdb": "duckdb",
    "bigquery": "google.cloud.bigquery",
    "snowflake": "snowflake.connector",
    "mongodb": "pymongo",
    "s3": "boto3",
    "gcs": "google.cloud.storage",
    "azure_blob": "azure.storage.blob",
    "gdrive": "googleapiclient",
    "sharepoint": "msal",
    "dropbox": "dropbox",
    "http_api": "urllib.request",
    "graphql": "urllib.request",
    "kafka": "confluent_kafka",
    "redis": "redis",
    "vector_db": "qdrant_client",
}


def scrub_uri_credentials(text: str) -> str:
    """Redact credentials in DSNs, query strings (?auth=), Bearer headers, JSON secrets, JWTs, and API tokens."""
    out = _SECRET_URI_RX.sub(r"\1[redacted]\3", text)
    out = _SECRET_QUERY_RX.sub(r"\1[redacted]", out)
    out = _SECRET_JSON_RX.sub(r"\1[redacted]\3", out)
    out = _SECRET_BEARER_RX.sub(r"\1[redacted_token]", out)
    out = _SECRET_JWT_RX.sub("[redacted_jwt]", out)
    out = _SECRET_TOKEN_RX.sub("[redacted_token]", out)
    return out


def fetch_local_source(
    source_path: str | Path,
    *,
    max_rows: int = 200,
    max_bytes: int = 4 * 1024 * 1024,
    glob_pattern: str = "*",
) -> dict[str, Any]:
    """Read-only bounded ingestion of local files, CSV/TSV/JSON/JSONL, or synced cloud-drive folders."""
    p = Path(source_path).resolve()
    if not p.exists():
        raise TargetFailure("not_found", f"Local portal source does not exist: {p}", operation="fetch_local_source")

    records: list[dict[str, Any]] = []
    truncated = False
    source_kind = "directory" if p.is_dir() else p.suffix.lower().lstrip(".") or "file"

    if p.is_dir():
        files = sorted(f for f in p.glob(glob_pattern) if f.is_file())
        if len(files) > max_rows:
            truncated = True
            files = files[:max_rows]
        text_exts = {".json", ".jsonl", ".csv", ".tsv", ".txt", ".md", ".py", ".yaml", ".yml", ".har", ".log", ".conf"}
        remaining_bytes = max_bytes
        for fp in files:
            st = fp.stat()
            raw_bytes = fp.read_bytes()[: min(st.st_size, 1024 * 1024)]
            digest = hashlib.sha256(raw_bytes.replace(b"\r\n", b"\n") if fp.suffix.lower() in text_exts else raw_bytes).hexdigest()
            if fp.suffix.lower() in text_exts and len(raw_bytes) <= remaining_bytes:
                content_val: str | None = scrub_uri_credentials(raw_bytes.decode("utf-8", errors="replace").replace("\r\n", "\n"))
                enc = "utf-8"
                remaining_bytes -= len(raw_bytes)
            else:
                content_val = None
                enc = "binary_sha256_only"
            records.append({
                "root": p.name,
                "path": fp.relative_to(p).as_posix(),
                "size_bytes": st.st_size,
                "extension": fp.suffix.lower(),
                "sha256": digest,
                "sha256_prefix": digest[:16],
                "content_encoding": enc,
                "content": content_val,
            })
    else:
        size = p.stat().st_size
        if size > max_bytes:
            raise TargetFailure("selection", f"Source file exceeds max_bytes ({size} > {max_bytes})", operation="fetch_local_source")
        ext = p.suffix.lower()
        raw_text = p.read_text(encoding="utf-8", errors="replace")
        if ext in (".csv", ".tsv"):
            delim = "\t" if ext == ".tsv" else ","
            reader = csv.DictReader(raw_text.splitlines(), delimiter=delim)
            for idx, row in enumerate(reader):
                if idx >= max_rows:
                    truncated = True
                    break
                records.append({str(k): scrub_uri_credentials(str(v)) for k, v in row.items()})
        elif ext in (".jsonl", ".ndjson"):
            for line in raw_text.splitlines():
                s = line.strip()
                if not s:
                    continue
                if len(records) >= max_rows:
                    truncated = True
                    break
                obj = json.loads(s)
                records.append(obj if isinstance(obj, dict) else {"value": obj})
        elif ext == ".json":
            obj = json.loads(raw_text)
            if isinstance(obj, list):
                if len(obj) > max_rows:
                    truncated = True
                    obj = obj[:max_rows]
                records = [item if isinstance(item, dict) else {"value": item} for item in obj]
            elif isinstance(obj, dict):
                records = [obj]
            else:
                records = [{"value": obj}]
        else:
            lines = raw_text.splitlines()
            if len(lines) > max_rows:
                truncated = True
                lines = lines[:max_rows]
            records = [{"line": i + 1, "text": scrub_uri_credentials(line)} for i, line in enumerate(lines)]

    columns = sorted({k for r in records if isinstance(r, dict) for k in r})
    data = {
        "schema": "portal_core.records/1",
        "source_path": p.name,
        "source_kind": source_kind,
        "record_count": len(records),
        "truncated": truncated,
        "columns": columns,
        "records": records,
    }
    return make_envelope(
        target_path=p.name,
        detected_kind="portal_local_source",
        facets={"local_source": {"state": "available", "data": data}},
    )


def query_sqlite_readonly(
    db_path: str | Path,
    sql: str,
    *,
    max_rows: int = 200,
) -> dict[str, Any]:
    """Execute a strictly read-only SQL query against a SQLite database via stdlib sqlite3."""
    p = Path(db_path).resolve()
    if not p.is_file():
        raise TargetFailure("not_found", f"SQLite database not found: {p}", operation="query_sqlite_readonly")

    cleaned = sql.strip().rstrip(";").strip()
    if not cleaned:
        raise TargetFailure("malformed", "SQL query must be non-empty", operation="query_sqlite_readonly")
    if ";" in cleaned:
        raise TargetFailure("policy", "Multi-statement SQL is refused in read-only portal mode", operation="query_sqlite_readonly")
    if _MUTATING_SQL_RX.search(cleaned):
        raise TargetFailure("policy", "Mutating SQL statement refused in read-only portal mode", operation="query_sqlite_readonly")
    first_tok = cleaned.split(None, 1)[0].upper()
    if first_tok not in ("SELECT", "WITH", "PRAGMA", "EXPLAIN"):
        raise TargetFailure("policy", f"Unsupported read-only SQL verb: {first_tok!r}", operation="query_sqlite_readonly")
    if first_tok == "PRAGMA" and "=" in cleaned:
        raise TargetFailure("policy", "PRAGMA assignment refused in read-only portal mode", operation="query_sqlite_readonly")

    uri = f"file:{p.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        conn.row_factory = sqlite3.Row
        cur = conn.execute(cleaned)
        rows = cur.fetchmany(max_rows + 1)
        truncated = len(rows) > max_rows
        rows = rows[:max_rows]
        columns = [desc[0] for desc in (cur.description or ())]
        records = [
            {col: scrub_uri_credentials(row[col]) if isinstance(row[col], str) else row[col] for col in columns}
            for row in rows
        ]
    except sqlite3.Error as exc:
        raise TargetFailure("io", f"SQLite read-only query failed: {exc}", operation="query_sqlite_readonly") from exc
    finally:
        conn.close()

    data = {
        "database": p.name,
        "sql": cleaned,
        "columns": columns,
        "record_count": len(records),
        "truncated": truncated,
        "records": records,
    }
    return make_envelope(
        target_path=p.name,
        detected_kind="portal_sqlite_query",
        facets={"sqlite_query": {"state": "available", "data": data}},
    )


def _strict_bool(value: Any, *, default: bool = False, field: str = "") -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off"):
            return False
    raise TargetFailure("malformed", f"Expected boolean for {field or 'flag'}, got {value!r}", operation="audit_connector_spec")


def audit_connector_spec(spec: dict[str, Any], *, target_path: str = "<connector>") -> dict[str, Any]:
    """Audit DB/cloud-silo/API connector spec, scrub credentials, check driver, and enforce Agora policy bounds."""
    if not isinstance(spec, dict):
        raise TargetFailure("malformed", "Connector spec must be a JSON object", operation="audit_connector_spec")

    name = str(spec.get("name") or "unnamed-portal")
    kind = str(spec.get("kind") or "").lower()
    raw_uri = str(spec.get("uri") or "")
    sanitized_uri = scrub_uri_credentials(raw_uri)
    read_only = _strict_bool(spec.get("read_only"), default=True, field="read_only")
    policy_mode = str(spec.get("policy_mode") or "per_artifact")
    allowed_sources = set(spec.get("allowed_source_ids") or [])
    requested_sources = set(spec.get("requested_source_ids") or [])
    cursor_scope = set(spec.get("cursor_source_ids") or [])
    payload_bytes = int(spec.get("payload_bytes", 0))
    metadata_bytes = int(spec.get("metadata_bytes", 0))
    correlation_id = str(spec.get("correlation_id") or "portal-corr-001")

    violations: list[str] = []
    if kind not in SUPPORTED_CONNECTOR_KINDS:
        violations.append(f"Unsupported connector kind {kind!r}")
    if not raw_uri:
        violations.append("Connector URI/path is required")
    if not read_only:
        violations.append("Portal-Hub requires read_only=true by default unless explicitly approved")
    if policy_mode not in ("per_artifact", "homogeneous_source"):
        violations.append(f"Invalid policy_mode {policy_mode!r}")
    if payload_bytes > 256 * 1024 * 1024:
        violations.append(f"Payload size {payload_bytes} exceeds 256 MB streaming cap")
    if metadata_bytes > 64 * 1024:
        violations.append(f"Metadata envelope {metadata_bytes} exceeds 64 KB cap")
    if not _SAFE_CORR_RX.match(correlation_id):
        violations.append(f"Invalid correlation_id {correlation_id!r}")
    if cursor_scope and allowed_sources and not cursor_scope.issubset(allowed_sources):
        violations.append("Cursor scope exceeds allowed_source_ids; cursor must be invalidated")

    permitted_intersection = sorted(requested_sources & allowed_sources) if allowed_sources else sorted(requested_sources)
    denied_sources = sorted(requested_sources - allowed_sources) if allowed_sources else []

    driver_mod = OPTIONAL_DRIVER_MODULES.get(kind)
    driver_available = True if driver_mod is None else (importlib.util.find_spec(driver_mod.split(".")[0]) is not None)
    credentials_redacted = sanitized_uri != raw_uri

    data = {
        "name": name,
        "kind": kind,
        "sanitized_uri": sanitized_uri,
        "credentials_redacted": credentials_redacted,
        "read_only": read_only,
        "driver_module": driver_mod or "stdlib",
        "driver_available": driver_available,
        "policy_mode": policy_mode,
        "permitted_sources": permitted_intersection,
        "masked_not_found_count": len(denied_sources),
        "valid": len(violations) == 0,
        "violations": violations,
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="portal_connector_audit",
        facets={"connector_audit": {"state": "available", "data": data}},
    )


_CORE_ENV_KEYS = frozenset({
    "HOME", "LANG", "LC_ALL", "LC_CTYPE", "LOGNAME", "PATH", "SHELL",
    "TERM", "TMPDIR", "TEMP", "TMP", "USER", "USERNAME", "TZ",
    "SYSTEMROOT", "COMSPEC", "PYTHONIOENCODING",
})
_DEFAULT_SECRET_ENV_EXCLUDES = ("*KEY*", "*SECRET*", "*TOKEN*")


def filter_subprocess_env(env: dict[str, str], env_policy: dict[str, Any] | None = None) -> dict[str, str]:
    """Filter child-process environment variables under shell_environment_policy."""
    if not isinstance(env_policy, dict) or not env_policy:
        return dict(env)
    inherit = str(env_policy.get("inherit") or "all").lower()
    if inherit == "none":
        out: dict[str, str] = {}
    elif inherit == "core":
        out = {k: v for k, v in env.items() if k.upper() in _CORE_ENV_KEYS or k in _CORE_ENV_KEYS}
    elif inherit == "all":
        out = dict(env)
    else:
        raise TargetFailure("malformed", f"Unsupported env_policy inherit={inherit!r}", operation="filter_subprocess_env")

    ignore_defaults = env_policy.get("ignore_default_excludes", True)
    excludes: list[str] = list(_DEFAULT_SECRET_ENV_EXCLUDES) if ignore_defaults is False else []
    excludes.extend(str(p).strip() for p in (env_policy.get("exclude") or ()) if isinstance(p, str) and p.strip())
    if excludes:
        upper_pats = [p.upper() for p in excludes]
        out = {k: v for k, v in out.items() if not any(fnmatch.fnmatchcase(k.upper(), p) for p in upper_pats)}

    only = [str(p).upper() for p in (env_policy.get("include_only") or ()) if isinstance(p, str) and p.strip()]
    if only:
        out = {k: v for k, v in out.items() if any(fnmatch.fnmatchcase(k.upper(), p) for p in only)}

    for k, v in (env_policy.get("set") or {}).items():
        if isinstance(k, str) and k and v is not None:
            out[k] = str(v)
    return out


def audit_env_policy(
    spec: dict[str, Any],
    *,
    sample_env: dict[str, str] | None = None,
    target_path: str = "<env_policy>",
) -> dict[str, Any]:
    """Audit a subprocess environment scrubbing policy and preview dropped secret keys."""
    if not isinstance(spec, dict):
        raise TargetFailure("malformed", "env_policy spec must be a JSON object", operation="audit_env_policy")
    policy = spec.get("env_policy") if isinstance(spec.get("env_policy"), dict) else spec
    env_in = dict(sample_env if sample_env is not None else (spec.get("sample_env") or {}))
    violations: list[str] = []
    if policy.get("inherit", "all") not in ("all", "core", "none"):
        violations.append(f"Unsupported inherit mode {policy.get('inherit')!r}")
    if bool(policy.get("ignore_default_excludes", False)) and str(policy.get("inherit", "all")).lower() == "all":
        violations.append("ignore_default_excludes=true with inherit='all' may leak secret env vars to child tools")

    filtered = filter_subprocess_env(env_in, {**policy, "inherit": policy.get("inherit", "all") if policy.get("inherit") in ("all", "core", "none") else "all"})
    dropped = sorted(k for k in env_in if k not in filtered)
    data = {
        "inherit": str(policy.get("inherit") or "all").lower(),
        "ignore_default_excludes": policy.get("ignore_default_excludes", True),
        "input_key_count": len(env_in),
        "retained_key_count": len(filtered),
        "dropped_keys": dropped,
        "retained_keys": sorted(filtered.keys()),
        "valid": len(violations) == 0,
        "violations": violations,
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="portal_env_policy",
        facets={"env_policy_audit": {"state": "available", "data": data}},
    )


def _validate_profile_id(profile_id: str, *, operation: str) -> str:
    clean = str(profile_id or "").strip()
    if not clean or "/" in clean or "\\" in clean or ".." in clean or "*" in clean:
        raise TargetFailure(
            "selection",
            f"Invalid profile_id {profile_id!r} for profile-scoped secrets",
            operation=operation,
        )
    return clean


def _scrub_known_secrets(text: str, known_values: list[str] | tuple[str, ...]) -> str:
    out = scrub_uri_credentials(text)
    for raw in known_values:
        if raw and len(raw) >= 4 and raw in out:
            out = out.replace(raw, "<REDACTED>")
    return out


class ProfileSecretStore:
    """Strict profile-scoped secret store with zero global fallback and no per-turn memoization."""

    no_per_turn_memoization: bool = True
    allow_global_fallback: bool = False

    def __init__(
        self,
        profile_secrets: dict[str, dict[str, str]] | None = None,
        *,
        global_secrets: dict[str, str] | None = None,
    ) -> None:
        self._profiles: dict[str, dict[str, str]] = {}
        self._global_secrets: dict[str, str] = dict(global_secrets or {})
        for pid, kvs in (profile_secrets or {}).items():
            valid_pid = _validate_profile_id(pid, operation="ProfileSecretStore.__init__")
            self._profiles[valid_pid] = {str(k): str(v) for k, v in dict(kvs).items()}

    def _all_known_values(self) -> list[str]:
        vals = [v for kvs in self._profiles.values() for v in kvs.values()]
        vals.extend(self._global_secrets.values())
        return vals

    def set_secret(self, profile_id: str, key: str, value: str) -> None:
        pid = _validate_profile_id(profile_id, operation="ProfileSecretStore.set_secret")
        k = str(key or "").strip()
        if not k:
            raise TargetFailure("selection", "Secret key must be non-empty", operation="ProfileSecretStore.set_secret")
        self._profiles.setdefault(pid, {})[k] = str(value)

    def revoke_secret(self, profile_id: str, key: str) -> bool:
        pid = _validate_profile_id(profile_id, operation="ProfileSecretStore.revoke_secret")
        bucket = self._profiles.get(pid)
        if not bucket or key not in bucket:
            return False
        del bucket[key]
        return True

    def list_keys(self, profile_id: str) -> tuple[str, ...]:
        pid = _validate_profile_id(profile_id, operation="ProfileSecretStore.list_keys")
        return tuple(sorted(self._profiles.get(pid, {})))

    def resolve(self, profile_id: str, key: str) -> str:
        """Resolve secret strictly from ``profile_id`` without falling back to global or other profiles."""
        pid = _validate_profile_id(profile_id, operation="ProfileSecretStore.resolve")
        k = str(key or "").strip()
        if not k:
            raise TargetFailure("selection", "Secret key must be non-empty", operation="ProfileSecretStore.resolve")
        bucket = self._profiles.get(pid)
        if bucket is None or k not in bucket:
            msg = f"Secret key {k!r} not configured for profile {pid!r} (fail-closed; global fallback disabled)"
            raise TargetFailure("access", _scrub_known_secrets(msg, self._all_known_values()), operation="ProfileSecretStore.resolve")
        return bucket[k]

    def format_safe_error(self, message: str) -> str:
        return _scrub_known_secrets(str(message), self._all_known_values())


def audit_profile_secret_scope(
    spec: dict[str, Any],
    *,
    target_path: str = "<profile_secret_scope>",
) -> dict[str, Any]:
    """Audit profile secret configuration for zero cross-profile fallback, no memoization & scrubbed errors."""
    if not isinstance(spec, dict):
        raise TargetFailure("malformed", "profile secret audit spec must be a dict", operation="audit_profile_secret_scope")
    active_profile = _validate_profile_id(str(spec.get("active_profile") or ""), operation="audit_profile_secret_scope")
    raw_profiles = spec.get("profile_secrets") or {}
    raw_global = spec.get("global_secrets") or {}
    required_keys = [str(k) for k in (spec.get("required_keys") or [])]
    error_logs = [str(e) for e in (spec.get("error_logs") or [])]

    store = ProfileSecretStore(raw_profiles if isinstance(raw_profiles, dict) else {}, global_secrets=raw_global if isinstance(raw_global, dict) else {})
    violations: list[str] = []
    if bool(spec.get("fallback_to_global", False)):
        violations.append("cross_profile_fallback_forbidden: fallback_to_global=True violates strict profile secret isolation")
    if bool(spec.get("memoize_across_turns", False)):
        violations.append("per_turn_secret_memoization_forbidden: memoize_across_turns=True risks stale/cross-profile credentials")

    missing_keys: list[str] = []
    for rk in required_keys:
        try:
            store.resolve(active_profile, rk)
        except TargetFailure:
            missing_keys.append(rk)
    if missing_keys:
        violations.append(f"missing_profile_secrets:{active_profile}:{','.join(sorted(missing_keys))}")

    leaked_error_logs = 0
    scrubbed_logs: list[str] = []
    for entry in error_logs:
        cleaned = store.format_safe_error(entry)
        if cleaned != entry:
            leaked_error_logs += 1
        scrubbed_logs.append(cleaned)
    if leaked_error_logs > 0:
        violations.append(f"unscrubbed_secret_in_error_log:{leaked_error_logs}")

    data = {
        "active_profile": active_profile,
        "profile_count": len(raw_profiles) if isinstance(raw_profiles, dict) else 0,
        "profile_keys": list(store.list_keys(active_profile)),
        "missing_required_keys": missing_keys,
        "global_fallback_allowed": False,
        "per_turn_memoization_allowed": False,
        "leaked_error_logs_detected": leaked_error_logs,
        "scrubbed_error_logs": scrubbed_logs,
        "isolated": len(violations) == 0,
        "violations": violations,
    }
    return make_envelope(
        target_path=target_path,
        detected_kind="portal_profile_secret_audit",
        facets={"profile_secret_scope": {"state": "available", "data": data}},
    )
