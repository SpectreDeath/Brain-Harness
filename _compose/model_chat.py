"""Model-chat service: declared request -> sealed gateway routing decision -> (only if routed) one bounded live call.

Safety shape (all enforced here, each with a permanent negative test):

* Every send is routed through the portal-hub model gateway (``route-model``, invoked as a harness CLI so
  ``_compose`` never imports a ``harness.*`` core). The decision seal, expiry, request binding and candidate
  chain are re-verified here before any network call; refused/paused/expired/forged decisions make **no call**.
* A manual model pick is only a *preference* fed to routing. Fallbacks follow the declaration (free endpoints
  fall back to free endpoints only); the result always says which endpoint was picked vs chosen vs called.
* Model output is data: it is returned verbatim for display, never parsed as commands, never executed and
  never applied (no shell, no file writes, no patch application). ``tool_calls`` are rendered only.
* API keys are read from the environment at call time, only placed in the request ``Authorization`` header,
  and never appear in any record, transcript, error or export.
* Investigation-class material is never routed to an external (may-train) endpoint.
* Retries are bounded and visible; HTTP 429 is never retried; each attempt against a free external cap is
  counted locally because failed calls count against the provider's daily cap.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import threading
import time
import uuid
from typing import Any, Callable, Protocol

from .dag_runner import invoke_harness_cli
from .io_guard import ComposeFailure
from . import model_registry as mr
from . import permission_evaluator as pe
from .model_http import HttpRequest, HttpResult, Transport, http_request, json_loads_strict

VALID_TASK_CLASSES = frozenset({"plan", "execute", "check", "triage", "hard-reasoning"})
DATA_CLASSES = frozenset({"general", "investigation"})
MAX_PROMPT_CHARS = 32_000
MAX_HISTORY_CHARS = 48_000
MAX_TOKENS_CEILING = 32_768
MAX_ATTEMPTS = 3
MAX_TOOL_CALLS_RENDERED = 16
MAX_TOOL_ARGS_CHARS = 4_000
RESPONSE_MAX_BYTES = 2 * 1024 * 1024
SEAL_PREFIX = "mgrd:"
GATEWAY_TARGET = "model-chat"
_REQUEST_ID_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,79}$")

GatewayRunner = Callable[[dict[str, Any]], dict[str, Any]]


class Recorder(Protocol):
    def record(self, run: dict[str, Any]) -> dict[str, Any]: ...
    def record_attempt(self, attempt_row: dict[str, Any]) -> dict[str, Any]: ...


def compute_seal(decision: dict[str, Any]) -> str:
    """Re-derive the ``mgrd:`` seal exactly as the gateway does (canonical JSON, sorted keys, no seal field)."""
    body = {k: v for k, v in decision.items() if k != "decision_seal"}
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return SEAL_PREFIX + hashlib.sha256(canon.encode("utf-8")).hexdigest()


def seal_short(seal: Any) -> str | None:
    return seal[: len(SEAL_PREFIX) + 12] if isinstance(seal, str) and seal.startswith(SEAL_PREFIX) else None


def cli_gateway_runner(workspace_root: str | Path) -> GatewayRunner:
    """Route through ``harness-portal-hub route-model`` (manifest in a scratch file; the manifest holds no secrets)."""
    root = Path(workspace_root).resolve()

    def run(manifest: dict[str, Any]) -> dict[str, Any]:
        tmp_dir = root / ".compose_state" / "model_chat" / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        path = tmp_dir / f"route-{uuid.uuid4().hex}.json"
        path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        try:
            out = invoke_harness_cli(root, "harness-portal-hub", ["route-model", str(path), "--detail", "summary"], operation="model_chat_route")
        finally:
            path.unlink(missing_ok=True)
        if not isinstance(out, dict):
            raise ComposeFailure("malformed", "Gateway returned a non-object report", operation="model_chat_route")
        return out

    return run


# --------------------------------------------------------------------------- request declaration


def _strict_int(body: dict[str, Any], key: str, default: int | None, lo: int, hi: int) -> int:
    if key not in body or body[key] is None:
        if default is None:
            raise ComposeFailure("selection", f"{key} is required", operation="model_chat_declare")
        return default
    v = body[key]
    if not mr.is_strict_int(v) or v < lo or v > hi:
        raise ComposeFailure("selection", f"{key} must be an integer in [{lo}, {hi}]", operation="model_chat_declare")
    return v


def declare_request(body: Any) -> dict[str, Any]:
    """Validate a chat send declaration. Missing/empty/null/wrong-typed fields fail closed (400, no run)."""
    if not isinstance(body, dict):
        raise ComposeFailure("malformed", "Request body must be a JSON object", operation="model_chat_declare")
    rid = body.get("request_id")
    if not isinstance(rid, str) or not _REQUEST_ID_RX.match(rid):
        raise ComposeFailure("selection", "request_id must be a 1-80 char id ([A-Za-z0-9._-])", operation="model_chat_declare")
    task_class = body.get("task_class")
    if not isinstance(task_class, str) or task_class not in VALID_TASK_CLASSES:
        raise ComposeFailure("selection", f"task_class must be one of {sorted(VALID_TASK_CLASSES)}", operation="model_chat_declare")
    data_class = body.get("data_class")
    if not isinstance(data_class, str) or data_class not in DATA_CLASSES:
        raise ComposeFailure("selection", f"data_class must be one of {sorted(DATA_CLASSES)} (explicit, never defaulted)", operation="model_chat_declare")
    prompt = body.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ComposeFailure("selection", "prompt must be a non-empty string", operation="model_chat_declare")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise ComposeFailure("selection", f"prompt exceeds {MAX_PROMPT_CHARS} characters", operation="model_chat_declare")
    endpoint = body.get("endpoint")
    if endpoint is not None and (not isinstance(endpoint, str) or not endpoint.strip()):
        raise ComposeFailure("selection", "endpoint must be a label string when provided", operation="model_chat_declare")
    model_id = body.get("model_id")
    if model_id is not None and (not isinstance(model_id, str) or not model_id.strip()):
        raise ComposeFailure("selection", "model_id must be a string when provided", operation="model_chat_declare")
    task_id = body.get("task_id")
    if task_id is not None and (not isinstance(task_id, str) or not re.fullmatch(r"[A-Za-z0-9._\-]{1,64}", task_id)):
        raise ComposeFailure("selection", "task_id must be a short token when provided", operation="model_chat_declare")
    use_history = body.get("use_history", True)
    if not mr.is_strict_bool(use_history):
        raise ComposeFailure("selection", "use_history must be a strict boolean", operation="model_chat_declare")
    return {
        "request_id": rid,
        "task_class": task_class,
        "data_class": data_class,
        "prompt": prompt,
        "endpoint": endpoint.strip() if isinstance(endpoint, str) else None,
        "model_id": model_id.strip() if isinstance(model_id, str) else None,
        "task_id": task_id,
        "max_tokens": _strict_int(body, "max_tokens", 1024, 1, MAX_TOKENS_CEILING),
        "max_loops": _strict_int(body, "max_loops", 1, 1, 4),
        "max_attempts": _strict_int(body, "max_attempts", 1, 1, MAX_ATTEMPTS),
        "timeout_s": _strict_int(body, "timeout_s", 0, 0, 600) or None,
        "use_history": use_history,
    }


# --------------------------------------------------------------------------- response parsing


def _finite_number(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
        return None
    return float(v)


def parse_completion(body: Any) -> dict[str, Any]:
    """Parse an OpenAI-compatible completion. Absent fields stay ``None`` (never invented)."""
    if not isinstance(body, dict):
        return {"ok": False, "reason": "unparseable_response"}
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return {"ok": False, "reason": "no_choices"}
    choice = choices[0]
    msg = choice.get("message")
    if not isinstance(msg, dict):
        return {"ok": False, "reason": "no_message"}
    content = msg.get("content")
    if content is not None and not isinstance(content, str):
        return {"ok": False, "reason": "content_not_string"}
    tool_calls: list[dict[str, Any]] = []
    valid = 0
    raw_calls = msg.get("tool_calls")
    total = 0
    if isinstance(raw_calls, list):
        total = len(raw_calls)
        for tc in raw_calls:
            fn = tc.get("function") if isinstance(tc, dict) else None
            name = fn.get("name") if isinstance(fn, dict) else None
            args = fn.get("arguments") if isinstance(fn, dict) else None
            parsed_ok = False
            if isinstance(name, str) and name and isinstance(args, str):
                try:
                    parsed_ok = isinstance(json_loads_strict(args), dict)
                except ValueError:
                    parsed_ok = False
            valid += 1 if parsed_ok else 0
            if len(tool_calls) < MAX_TOOL_CALLS_RENDERED:
                tool_calls.append({"name": name if isinstance(name, str) else None,
                                   "arguments": (args if isinstance(args, str) else json.dumps(args, ensure_ascii=False, default=str))[:MAX_TOOL_ARGS_CHARS],
                                   "arguments_valid_json_object": parsed_ok, "executed": False})
    usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
    timings = body.get("timings") if isinstance(body.get("timings"), dict) else {}
    prompt_tokens = usage.get("prompt_tokens")
    out_tokens = usage.get("completion_tokens")
    if not (mr.is_strict_int(prompt_tokens) and prompt_tokens >= 0):
        prompt_tokens = timings.get("prompt_n") if mr.is_strict_int(timings.get("prompt_n")) and timings.get("prompt_n") >= 0 else None
    if not (mr.is_strict_int(out_tokens) and out_tokens >= 0):
        out_tokens = timings.get("predicted_n") if mr.is_strict_int(timings.get("predicted_n")) and timings.get("predicted_n") >= 0 else None
    actual_model = body.get("model")
    actual_model = actual_model if isinstance(actual_model, str) and actual_model.strip() and len(actual_model) <= 200 else None
    finish = choice.get("finish_reason")
    return {
        "ok": True, "content": content, "tool_calls": tool_calls, "tool_calls_total": total, "tool_calls_valid": valid,
        "finish_reason": finish if isinstance(finish, str) else None,
        "prompt_tokens": prompt_tokens, "output_tokens": out_tokens, "actual_model": actual_model,
        "decode_tokens_per_s": _finite_number(timings.get("predicted_per_second")),
        "timings_present": bool(timings), "usage_present": bool(usage),
    }


def _provider_error_code(res: HttpResult) -> str:
    """Map a non-2xx provider reply to a named outcome; only whitelisted fragments of the error are consulted."""
    status = res.status
    snippet = ""
    try:
        body = json_loads_strict(res.body.decode("utf-8", "replace")) if res.body else None
        err = body.get("error") if isinstance(body, dict) else None
        msg = err.get("message") if isinstance(err, dict) else err
        snippet = msg.lower() if isinstance(msg, str) else ""
    except ValueError:
        snippet = ""
    if status == 429:
        return "rate_limited"
    if status in (401, 403):
        return "auth_failed"
    if status == 404 or (status in (400, 422) and "model" in snippet and ("not found" in snippet or "not a valid" in snippet or "no endpoints" in snippet or "does not exist" in snippet)):
        return "model_not_found"
    return f"http_{status}"


# --------------------------------------------------------------------------- service


def _is_external_safe_turn(msg: Any) -> bool:
    """Only turns strictly tagged ``data_class == "general"`` may leave for an external may-train endpoint.

    Missing, null, bool, non-string, cased, whitespace-padded, encoded, or aliased classes fail closed
    and are treated as investigation-bound (excluded from external sends/exports).
    """
    return isinstance(msg, dict) and type(msg.get("data_class")) is str and msg.get("data_class") == "general"


class ModelChatService:
    """One in-memory chat session bound to one workspace. Thread-safe; double-send of a request_id is idempotent."""

    def __init__(
        self,
        workspace_root: str | Path,
        *,
        registry: dict[str, Any] | None = None,
        transport: Transport = http_request,
        gateway_runner: GatewayRunner | None = None,
        recorder: Recorder | None = None,
        clock: Callable[[], datetime] | None = None,
        env: dict[str, str] | None = None,
        permission_rules: list[dict[str, Any]] | None = None,
        permission_config_path: str | Path | None = None,
        headless: bool | None = None,
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self._registry = registry
        self.transport = transport
        self.gateway_runner = gateway_runner or cli_gateway_runner(self.workspace_root)
        self.recorder = recorder
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.env = env
        # Send-gate policy: operator-declared rules (ctor) win; otherwise the human-written permission config
        # file is loaded on EVERY send. Absent/empty rules = ask (headless = deny). Never a hardcoded allow.
        self._gate_rules = permission_rules
        self._gate_config_path = Path(permission_config_path) if permission_config_path is not None else None
        self._gate_headless = headless
        self._approved_sends: set[str] = set()
        self._pending_sends: dict[str, dict[str, Any]] = {}
        self.store = mr.ProbeStore()
        self._lock = threading.RLock()
        self.messages: list[dict[str, Any]] = []
        self._results: dict[str, dict[str, Any] | None] = {}
        self._used_decision_ids: set[str] = set()

    # ---- registry / picker state

    @property
    def registry(self) -> dict[str, Any]:
        if self._registry is None:
            self._registry = mr.load_registry(self.workspace_root, env=self.env)
        return self._registry

    def reload_registry(self) -> dict[str, Any]:
        with self._lock:
            self._registry = mr.load_registry(self.workspace_root, env=self.env)
            return self._registry

    def picker_state(self, *, refresh: bool = False) -> dict[str, Any]:
        """Everything the picker panel shows, derived from data (probes, caches) -- nothing hard-coded, nothing invented."""
        reg = self.registry
        now = self.clock()
        probe_age = reg["settings"]["probe_max_age_s"]
        cache_age = reg["settings"]["models_cache_max_age_s"]
        eps: list[dict[str, Any]] = []
        for ep in reg["endpoints"]:
            cs = mr.callable_state(ep, self.env)
            probe = mr.get_probe(self.store, ep, self.transport, now=now, max_age_s=probe_age, refresh=refresh) if ep["kind"] != "cap_metered" else \
                {"status": "unknown", "reason": "cap_metered_not_probed", "probed_at_utc": None, "age_s": None}
            item: dict[str, Any] = {
                "label": ep["label"], "kind": ep["kind"], "cost_class": ep["cost_class"], "transport": ep["transport"],
                "gateway_id": mr.gateway_identity(ep),
                "model_id": ep["model_id"], "context_limit": ep["bounds"]["context_limit"], "max_tokens": ep["bounds"]["max_tokens"],
                "privacy_label": ep["privacy_label"], "may_train": ep["may_train"], "fallbacks": ep["fallbacks"], "description": ep["description"],
                "key_state": mr.key_state(ep, self.env), "callable": cs["callable"], "mode": cs["mode"], "mode_reason": cs["reason_code"],
                "probe": probe, "probe_max_age_s": probe_age,
            }
            if ep["kind"] == "external_free":
                item["discovered_models"] = mr.discover_free_models(self.store, ep, self.transport, now=now, max_age_s=cache_age, refresh=refresh)
                item["daily_budget"] = mr.fetch_free_budget(self.store, ep, self.transport, now=now, env=self.env, refresh=refresh)
            eps.append(item)
        return {
            "schema": "compose_core.model_chat_picker/1", "as_of_utc": mr.utc_iso(now), "source": reg.get("source"),
            "endpoints": eps, "refused_declarations": reg["refused"], "deny_all": len(reg["endpoints"]) == 0,
            "decision_ttl_s": reg["settings"]["decision_ttl_s"],
        }

    # ---- conversation state

    def transcript(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(m) for m in self.messages]

    def reset(self) -> None:
        with self._lock:
            self.messages.clear()

    def export_transcript(self, *, external_safe: bool = False) -> dict[str, Any]:
        """Explicit user action only: the one place prompt/response bodies leave memory (returned to the browser).

        Every exported message carries its bound ``data_class`` and ``task_class``. When ``external_safe=True``,
        any turn whose ``data_class`` is not strictly ``"general"`` is excluded (fail-closed) and counted.
        """
        if not mr.is_strict_bool(external_safe):
            raise ComposeFailure("selection", "external_safe must be a strict boolean", operation="model_chat_export")
        with self._lock:
            all_msgs = [dict(m) for m in self.messages]
        labelled: list[dict[str, Any]] = []
        excluded = 0
        for m in all_msgs:
            dc = m.get("data_class") if type(m.get("data_class")) is str else "unknown"
            safe = _is_external_safe_turn(m)
            if external_safe and not safe:
                excluded += 1
                continue
            labelled.append({**m, "data_class": dc, "task_class": m.get("task_class") if isinstance(m.get("task_class"), str) else "unknown"})
        return {
            "schema": "compose_core.model_chat_transcript/1",
            "exported_at_utc": mr.utc_iso(self.clock()),
            "external_safe": external_safe,
            "contains_investigation_or_unknown": any(not _is_external_safe_turn(m) for m in labelled),
            "total_turns": len(all_msgs),
            "included_turns": len(labelled),
            "excluded_privacy": excluded,
            "truncated": 0,
            "excluded_turns": excluded,
            "reconciled": (len(labelled) + excluded + 0) == len(all_msgs),
            "messages": labelled,
        }

    # ---- send gate (single evaluator path for every POST; see surface_inventory)

    @staticmethod
    def send_digest(
        *,
        endpoint: str,
        model: str,
        prompt: str,
        config_sha256: str,
        agent_digest: str,
        messages: list[dict[str, str]] | None = None,
        max_attempts: int = 1,
    ) -> str:
        """Bind approval to the FULL POSTed payload (history messages in order + prompt + retry bound)."""
        canon = json.dumps(
            {
                "endpoint": endpoint,
                "model": model,
                "prompt": prompt,
                "messages": messages if messages is not None else [{"role": "user", "content": prompt}],
                "max_attempts": int(max_attempts),
                "config": config_sha256,
                "agent": agent_digest,
            },
            sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        )
        return hashlib.sha256(canon.encode("utf-8")).hexdigest()

    def approve_send(self, digest: Any, *, approve: Any) -> dict[str, Any]:
        """Human approval of ONE pending send, bound to its exact digest. Strict bool; single use."""
        if not mr.is_strict_bool(approve):
            raise ComposeFailure("selection", "approve must be a strict boolean", operation="model_chat_approve_send")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ComposeFailure("selection", "digest must be a 64-hex send digest", operation="model_chat_approve_send")
        with self._lock:
            pend = self._pending_sends.pop(digest, None)
            if pend is None:
                raise ComposeFailure("selection", "No matching pending send (unknown, replayed, or drifted digest)", operation="model_chat_approve_send")
            if approve:
                self._approved_sends.add(digest)
        return {"status": "ok", "approved": bool(approve), "digest": digest, "note": "re-send the same prompt with a NEW request_id to proceed; approval is single-use"}

    def pending_sends(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(v) for v in self._pending_sends.values()]

    def _gate_send(
        self,
        decl: dict[str, Any],
        run: dict[str, Any],
        ep: dict[str, Any],
        model: str,
        is_external: bool,
        *,
        messages: list[dict[str, str]] | None = None,
    ) -> bool:
        """Evaluate ``model_send``. Returns True to POST. Deny/ask-unapproved: zero posts, run marked."""
        gate = decl.get("_gate") or {}
        headless = gate.get("headless") if gate.get("headless") is not None else self._gate_headless
        cfg_sha = ""
        auto_mode = False
        sandbox = None
        if gate.get("rules") is not None:
            rules = list(gate["rules"])
            cfg_sha = str(gate.get("config_sha256") or "")
        elif self._gate_rules is not None:
            rules = list(self._gate_rules)
            cfg_sha = pe.compute_config_sha256(rules)
        else:
            cfg = pe.load_permission_config(self.workspace_root, config_path=self._gate_config_path)
            if cfg["status"] == "invalid":
                dec = pe._make_decision("deny", f"invalid_permission_config:{cfg['errors'][0] if cfg['errors'] else 'parse_error'}", tool="model_send", endpoint=ep["label"], config_sha256="")
                run["permission_decision"] = dec
                run["outcome"], run["refusal_code"], run["refusal_detail"] = "refused", dec["reason_code"], "blocked by permission evaluator"
                return False
            rules, cfg_sha = list(cfg["rules"]), cfg["config_sha256"]
            auto_mode, sandbox = bool(cfg.get("auto_mode")), cfg.get("sandbox")
            if headless is None:
                headless = bool(cfg.get("headless"))
        perm_dec = pe.evaluate_permission(
            tool="model_send", endpoint=ep["label"], may_train=is_external, data_class=decl["data_class"],
            rules=rules, headless=bool(headless), auto_mode=auto_mode, sandbox=sandbox,
        )
        run["permission_decision"] = perm_dec
        if perm_dec["decision"] == "deny":
            run["outcome"], run["refusal_code"], run["refusal_detail"] = "refused", perm_dec["reason_code"], "blocked by permission evaluator"
            return False
        if perm_dec["decision"] == "ask":
            bound_msgs = messages if messages is not None else [{"role": "user", "content": decl["prompt"]}]
            digest = self.send_digest(
                endpoint=ep["label"],
                model=model,
                prompt=decl["prompt"],
                config_sha256=cfg_sha,
                agent_digest=str(gate.get("agent_digest") or ""),
                messages=bound_msgs,
                max_attempts=decl["max_attempts"],
            )
            with self._lock:
                approved = digest in self._approved_sends
                if approved:
                    self._approved_sends.discard(digest)  # single use: a retry/replay re-asks
            if not approved and not gate.get("pre_approved"):
                with self._lock:
                    self._pending_sends[digest] = {
                        "digest": digest,
                        "endpoint": ep["label"],
                        "model": model,
                        "reason": perm_dec["reason_code"],
                        "request_id": decl["request_id"],
                        "messages_count": len(bound_msgs),
                        "max_attempts": decl["max_attempts"],
                    }
                run["outcome"], run["refusal_code"] = "paused_approval", "human_approval_required"
                run["refusal_detail"] = "model_send is ask: approve this exact send (endpoint+model+full messages+max_attempts+config+agent digest) to post"
                run["pending_send_digest"] = digest
                run["called_endpoint"] = None
                return False
        return True

    # ---- send

    def send(
        self,
        body: Any,
        *,
        gate_rules: list[dict[str, Any]] | None = None,
        gate_headless: bool | None = None,
        gate_config_sha256: str = "",
        gate_agent_digest: str = "",
        pre_approved: bool = False,
    ) -> dict[str, Any]:
        """Send one declared request. ``gate_*``/``pre_approved`` are IN-PROCESS only (the HTTP route passes the body alone)."""
        decl = declare_request(body)
        decl["_gate"] = {"rules": gate_rules, "headless": gate_headless, "config_sha256": gate_config_sha256, "agent_digest": gate_agent_digest, "pre_approved": bool(pre_approved)}
        rid = decl["request_id"]
        with self._lock:
            if rid in self._results:
                prior = self._results[rid]
                if prior is None:
                    return {"status": "ok", "duplicate": True, "in_flight": True, "run": None,
                            "note": "request_id already in flight; not re-sent and not re-debited"}
                return {**prior, "duplicate": True}
            self._results[rid] = None
        try:
            result = self._execute(decl)
        except Exception:
            with self._lock:
                self._results.pop(rid, None)
            raise
        with self._lock:
            self._results[rid] = result
        return {**result, "duplicate": False}

    def _refusal(self, decl: dict[str, Any], code: str, detail: str = "", *, routing: dict[str, Any] | None = None, started: float | None = None) -> dict[str, Any]:
        run = self._base_run(decl, outcome="refused", routing=routing)
        run["refusal_code"] = code
        run["refusal_detail"] = detail
        return self._finish(decl, run, reply=None, started=started)

    def _base_run(self, decl: dict[str, Any], *, outcome: str, routing: dict[str, Any] | None) -> dict[str, Any]:
        now = self.clock()
        routing = routing or {}
        return {
            "run_id": f"run-{uuid.uuid4().hex[:12]}", "request_id": decl["request_id"], "at_utc": mr.utc_iso(now), "date": now.strftime("%Y-%m-%d"),
            "task_class": decl["task_class"], "data_class": decl["data_class"], "task_id": decl["task_id"],
            "picked_endpoint": decl["endpoint"], "chosen_endpoint": routing.get("chosen_endpoint"), "called_endpoint": None,
            "gateway_id": None,
            "decision_id": routing.get("decision_id"), "decision_seal": routing.get("decision_seal"), "decision_expires_at_utc": routing.get("expires_at_utc"),
            "requested_model": None, "actual_model": None, "actual_model_source": "absent",
            "free_lane_verified": None, "free_lane_mismatch": None,
            "outcome": outcome,
            "refusal_code": None, "refusal_detail": "", "prompt_tokens": None, "output_tokens": None, "wall_clock_s": None,
            "tool_calls_valid": 0, "tool_calls_total": 0, "attempts": [], "context_limit": None, "fallback_used": False,
            "history_privacy": {
                "total_turns": 0,
                "included_turns": 0,
                "excluded_privacy": 0,
                "truncated": 0,
                "excluded_turns": 0,
                "truncation_reason": None,
                "reconciled": True,
            },
            "verdict": None, "bounds": {"max_tokens": decl["max_tokens"], "max_loops": decl["max_loops"], "max_attempts": decl["max_attempts"]},
        }

    def _finish(self, decl: dict[str, Any], run: dict[str, Any], *, reply: dict[str, Any] | None, started: float | None, routing_view: dict[str, Any] | None = None) -> dict[str, Any]:
        run["total_s"] = round(time.monotonic() - started, 3) if started is not None else None
        ledger: dict[str, Any]
        if self.recorder is None:
            ledger = {"status": "not_configured", "reason": "no ledger recorder configured; run is NOT reported complete"}
        else:
            try:
                ledger = self.recorder.record(run)
            except Exception as exc:  # named failure; never swallowed into success
                ledger = {"status": "failed", "reason": f"ledger_write_failed:{type(exc).__name__}"}
        run["ledger"] = ledger
        run["run_complete"] = ledger.get("status") == "recorded"
        if run["outcome"] != "paused_approval":
            with self._lock:
                bound_dc = decl["data_class"] if decl["data_class"] in DATA_CLASSES else "unknown"
                bound_tc = decl["task_class"] if decl["task_class"] in VALID_TASK_CLASSES else "unknown"
                self.messages.append({
                    "role": "user", "content": decl["prompt"], "run_id": run["run_id"], "at_utc": run["at_utc"],
                    "data_class": bound_dc, "task_class": bound_tc,
                })
                if reply is not None and (reply.get("content") or reply.get("tool_calls")):
                    self.messages.append({
                        "role": "assistant", "content": reply.get("content") or "", "run_id": run["run_id"], "at_utc": run["at_utc"],
                        "endpoint": run["called_endpoint"], "model": run["actual_model"],
                        "data_class": bound_dc, "task_class": bound_tc,
                    })
                elif run["outcome"] != "completed":
                    self.messages.append({
                        "role": "system", "content": f"[{run['outcome']}: {run['refusal_code'] or run['outcome']}] {run['refusal_detail']}".strip(),
                        "run_id": run["run_id"], "at_utc": run["at_utc"],
                        "data_class": bound_dc, "task_class": bound_tc,
                    })
        return {"status": "ok", "run": run, "reply": reply, "routing": routing_view or self._routing_view(run)}

    @staticmethod
    def _routing_view(run: dict[str, Any], decision: dict[str, Any] | None = None) -> dict[str, Any]:
        d = decision or {}
        return {
            "decision": d.get("decision") or ("refused" if run["outcome"] == "refused" else None),
            "picked_endpoint": run["picked_endpoint"], "chosen_endpoint": run["chosen_endpoint"], "called_endpoint": run["called_endpoint"],
            "fallback_used": run["fallback_used"], "seal_short": seal_short(run["decision_seal"]), "decision_id": run["decision_id"],
            "expires_at_utc": run["decision_expires_at_utc"], "reason_codes": d.get("reason_codes") or [],
            "trace": d.get("fallback_chain_trace") or [], "refusal_code": run["refusal_code"], "refusal_detail": run["refusal_detail"],
        }

    # ---- the pipeline

    def _candidate_chain(self, picked: str, by_label: dict[str, dict[str, Any]]) -> list[str]:
        chain, queue = [], [picked]
        while queue:
            lbl = queue.pop(0)
            if lbl in chain or lbl not in by_label:
                continue
            chain.append(lbl)
            queue.extend(by_label[lbl]["fallbacks"])
        return chain

    def _execute(self, decl: dict[str, Any]) -> dict[str, Any]:
        started = time.monotonic()
        reg = self.registry
        by_label = {e["label"]: e for e in reg["endpoints"]}
        if not by_label:
            return self._refusal(decl, "no_endpoints_declared", "endpoint registry is empty: deny-all", started=started)
        picked = decl["endpoint"]
        if picked is None:
            return self._refusal(decl, "no_endpoint_selected", "pick an endpoint; auto-selection never chooses external endpoints", started=started)
        if picked not in by_label:
            return self._refusal(decl, "unknown_endpoint", "picked endpoint is not declared", started=started)
        pick_ep = by_label[picked]
        chain = self._candidate_chain(picked, by_label)

        # privacy: investigation material never reaches an external / may-train endpoint, picked or by fallback
        allowed = [lbl for lbl in chain if not (decl["data_class"] == "investigation" and by_label[lbl]["may_train"])]
        if decl["data_class"] == "investigation" and pick_ep["may_train"]:
            return self._refusal(decl, "investigation_material_external_refused", "investigation-class material is never routed to an external may-train endpoint", started=started)
        cs = mr.callable_state(pick_ep, self.env)
        if not cs["callable"]:
            msg = {"cap_metered_no_live_path": "cap-metered tier is manual escalation only; no live call path from this bench",
                   "key_missing": "endpoint requires an API key in its declared environment variable, which is not set",
                   "model_id_unset": "no model id configured for this endpoint"}.get(cs["reason_code"], cs["reason_code"])
            return self._refusal(decl, cs["reason_code"], msg, started=started)
        callable_chain = [lbl for lbl in allowed if mr.callable_state(by_label[lbl], self.env)["callable"]]

        # model override (free-only, gateway-bound, roster-aware)
        override = decl["model_id"]
        if override is not None:
            if pick_ep["kind"] == "local":
                return self._refusal(decl, "model_override_not_supported", "local endpoints serve their declared model", started=started)
            ok_m, m_err = mr.is_model_allowed_on_endpoint(pick_ep, override)
            if not ok_m:
                detail = (
                    "model belongs to a different gateway (never send kilo-auto/free to OpenRouter or reverse)"
                    if m_err == "model_gateway_mismatch"
                    else "only free-lane models may be used on a free endpoint"
                )
                return self._refusal(decl, m_err, detail, started=started)
            disc = self.store.models.get(picked)
            router_alias = "kilo-auto/free" if mr.is_kilo_gateway(pick_ep) else "openrouter/free"
            if disc is not None and override != router_alias:
                fetched = mr.parse_utc(disc["fetched_at_utc"])
                fresh = fetched is not None and 0 <= (self.clock() - fetched).total_seconds() <= reg["settings"]["models_cache_max_age_s"]
                if fresh and override not in {m["id"] for m in disc["models"]}:
                    return self._refusal(decl, "model_not_in_discovered_roster", "model id is not in the fresh discovered free roster", started=started)
            elif mr.is_kilo_gateway(pick_ep) and override != "kilo-auto/free":
                # On Kilo free lane, non-router overrides require a discovered isFree=true roster entry.
                return self._refusal(decl, "model_not_in_discovered_roster", "discover Kilo isFree=true roster before selecting a non-router model id", started=started)

        # free daily cap known to be exhausted -> no call
        if pick_ep["kind"] == "external_free":
            b = self.store.budgets.get(picked)
            if b and b.get("status") == "known" and b.get("remaining") == 0:
                return self._refusal(decl, "free_daily_cap_exhausted", "free-model daily request cap is used up (resets midnight UTC)", started=started)

        # probes + gateway manifest
        now = self.clock()
        probe_age = reg["settings"]["probe_max_age_s"]
        health: dict[str, Any] = {}
        for lbl in callable_chain:
            ev = mr.get_probe(self.store, by_label[lbl], self.transport, now=now, max_age_s=probe_age)
            entry: dict[str, Any] = {"status": ev["status"]}
            if ev.get("probed_at_utc"):
                entry["probed_at_utc"] = ev["probed_at_utc"]
            health[lbl] = entry
        decision_id = f"chat-{decl['request_id']}"
        with self._lock:
            if decision_id in self._used_decision_ids:
                return self._refusal(decl, "decision_id_replayed", "decision id already used in this session", started=started)
            self._used_decision_ids.add(decision_id)
        # Pre-compute privacy-filtered context: if any candidate endpoint in the chain may train,
        # estimate context safely over external-safe history only when the picked endpoint itself may train.
        context_tokens = self._estimate_context(decl, external_target=bool(pick_ep["may_train"]))
        manifest = self._build_manifest(reg, by_label, callable_chain, health, picked, decl, decision_id, context_tokens, now)
        try:
            report = self.gateway_runner(manifest)
        except ComposeFailure as exc:
            return self._refusal(decl, "gateway_error", f"{exc.failure_kind}: {exc.reason}"[:300], started=started)
        except Exception as exc:
            return self._refusal(decl, "gateway_error", type(exc).__name__, started=started)
        decisions = report.get("decisions") if isinstance(report, dict) else None
        if not isinstance(decisions, list) or len(decisions) != 1 or not isinstance(decisions[0], dict):
            return self._refusal(decl, "gateway_bad_report", "gateway report did not contain exactly one decision", started=started)
        decision = decisions[0]
        routing = {"decision_id": decision.get("decision_id"), "decision_seal": decision.get("decision_seal"), "expires_at_utc": decision.get("expires_at_utc"),
                   "chosen_endpoint": decision.get("chosen_endpoint")}
        verdict = self._verify_decision(decision, decision_id=decision_id, decl=decl, chain=callable_chain, by_label=by_label)
        if verdict is not None:
            run = self._base_run(decl, outcome="refused", routing=routing)
            run["refusal_code"], run["refusal_detail"] = verdict
            if decision.get("decision") != "routed":
                run["chosen_endpoint"] = None
            return self._finish(decl, run, reply=None, started=started, routing_view=self._routing_view(run, decision))

        chosen = decision["chosen_endpoint"]
        ep = by_label[chosen]
        run = self._base_run(decl, outcome="in_progress", routing=routing)
        run["fallback_used"] = chosen != picked
        run["context_limit"] = ep["bounds"]["context_limit"]
        run["gateway_id"] = mr.gateway_identity(ep)
        model = override if (override is not None and chosen == picked) else ep["model_id"]
        if ep["kind"] == "external_free":
            disc_cur = self.store.models.get(ep["label"])
            disc_ids: set[str] | None = None
            if disc_cur is not None:
                fetched_cur = mr.parse_utc(disc_cur.get("fetched_at_utc"))
                if fetched_cur is not None and 0 <= (self.clock() - fetched_cur).total_seconds() <= reg["settings"]["models_cache_max_age_s"]:
                    disc_ids = mr.discovered_allowed_ids(disc_cur)
            ok_m, m_err = mr.is_model_allowed_on_endpoint(ep, model, discovered_ids=disc_ids)
            if not ok_m:
                run["outcome"], run["refusal_code"], run["refusal_detail"] = "refused", m_err, "refusing to call a disallowed or unverified model id on this gateway"
                return self._finish(decl, run, reply=None, started=started, routing_view=self._routing_view(run, decision))
        run["requested_model"] = model
        run["called_endpoint"] = chosen
        reply = self._call(decl, run, ep, model)
        return self._finish(decl, run, reply=reply, started=started, routing_view=self._routing_view(run, decision))

    def _estimate_context(self, decl: dict[str, Any], *, external_target: bool = False) -> int:
        hist, _stats = self._history_messages(decl, external_target=external_target)
        chars = len(decl["prompt"]) + sum(len(m["content"]) for m in hist)
        return max(1, math.ceil(chars / 3))  # conservative prompt-side estimate; max_tokens is bounded separately

    def _history_messages(self, decl: dict[str, Any], *, external_target: bool = False) -> tuple[list[dict[str, str]], dict[str, Any]]:
        """Build conversation history bound by data_class and MAX_HISTORY_CHARS.

        When ``external_target=True`` (any ``external_free`` / ``may_train`` endpoint), ONLY turns strictly
        tagged ``data_class == "general"`` are included. All investigation and unknown/invalid/encoded/null
        turns (user + assistant) are excluded fail-closed and counted honestly in ``excluded_privacy``.
        Turns omitted because ``use_history=False`` or because they exceed ``MAX_HISTORY_CHARS`` (including
        a single turn larger than the cap) are counted honestly in ``truncated`` with a reason code so that
        ``included_turns + excluded_privacy + truncated == total_turns`` always reconciles.
        """
        with self._lock:
            raw_turns = [dict(m) for m in self.messages if m.get("role") in ("user", "assistant")]
        total_turns = len(raw_turns)
        if not decl["use_history"]:
            stats: dict[str, Any] = {
                "total_turns": total_turns,
                "included_turns": 0,
                "excluded_privacy": 0,
                "truncated": total_turns,
                "excluded_turns": 0,
                "truncation_reason": "use_history_disabled" if total_turns > 0 else None,
                "reconciled": (0 + 0 + total_turns) == total_turns,
            }
            return [], stats
        eligible: list[dict[str, str]] = []
        excluded_privacy = 0
        for m in raw_turns:
            if external_target and not _is_external_safe_turn(m):
                excluded_privacy += 1
                continue
            eligible.append({"role": str(m["role"]), "content": str(m.get("content") or "")})
        total_chars = 0
        kept: list[dict[str, str]] = []
        truncated = 0
        for m in reversed(eligible):
            content_len = len(m["content"])
            if total_chars + content_len > MAX_HISTORY_CHARS:
                truncated = len(eligible) - len(kept)
                break
            total_chars += content_len
            kept.append(m)
        kept_list = list(reversed(kept))
        included = len(kept_list)
        trunc_reason = "max_history_chars" if truncated > 0 else None
        stats = {
            "total_turns": total_turns,
            "included_turns": included,
            "excluded_privacy": excluded_privacy,
            "truncated": truncated,
            "excluded_turns": excluded_privacy,
            "truncation_reason": trunc_reason,
            "reconciled": (included + excluded_privacy + truncated) == total_turns,
        }
        return kept_list, stats

    def _build_manifest(self, reg: dict[str, Any], by_label: dict[str, dict[str, Any]], labels: list[str], health: dict[str, Any], picked: str,
                        decl: dict[str, Any], decision_id: str, context_tokens: int, now: datetime) -> dict[str, Any]:
        gw_kind = {"local": "local", "external_free": "external_free", "cap_metered": "executor"}
        endpoints = []
        for lbl in labels:
            ep = by_label[lbl]
            bounds = {"max_tokens": ep["bounds"]["max_tokens"], "context_limit": ep["bounds"]["context_limit"], "max_loops": ep["bounds"]["max_loops"]}
            if ep["kind"] == "local":
                bounds["loop_count"] = 1
            item: dict[str, Any] = {
                "label": lbl, "kind": gw_kind[ep["kind"]], "transport": ep["transport"], "endpoint_url": ep["endpoint_url"], "in_place": True, "vendored": False,
                "cost_class": ep["cost_class"], "bounds": bounds, "fallbacks": [f for f in ep["fallbacks"] if f in labels],
            }
            if ep["runtime"]:
                item["runtime"] = ep["runtime"]
            endpoints.append(item)
        return {
            "gateway_id": "model-chat-bench", "case_id": "model-chat", "as_of_utc": mr.utc_iso(now), "probe_max_age_s": reg["settings"]["probe_max_age_s"],
            "decision_ttl_s": reg["settings"]["decision_ttl_s"], "allowlist": sorted(labels), "endpoints": endpoints, "health_probes": health,
            "requests": [{"decision_id": decision_id, "task_class": decl["task_class"], "target": GATEWAY_TARGET, "preferred_endpoint": picked,
                          "requested_tokens": decl["max_tokens"], "requested_loops": decl["max_loops"], "context_tokens": context_tokens}],
            "notes": "Generated by model-chat bench; inert data, no secrets.",
        }

    def _verify_decision(self, d: dict[str, Any], *, decision_id: str, decl: dict[str, Any], chain: list[str], by_label: dict[str, dict[str, Any]]) -> tuple[str, str] | None:
        """Return (code, detail) to refuse, or None when the decision is routed, sealed, unexpired and bound to this request."""
        state = d.get("decision")
        if state != "routed":
            codes = d.get("reason_codes") if isinstance(d.get("reason_codes"), list) else []
            trace = [f"{t.get('endpoint')}: {','.join(t.get('reasons') or [])}" for t in (d.get("fallback_chain_trace") or []) if isinstance(t, dict) and not t.get("eligible", False)]
            detail = f"gateway {state!r}: {', '.join(str(c) for c in codes)}" + (f" | {'; '.join(trace)}" if trace else "")
            return ("gateway_refused" if state == "refused" else f"gateway_{state}" if isinstance(state, str) else "gateway_no_decision", detail[:600])
        seal = d.get("decision_seal")
        if not isinstance(seal, str) or not seal.startswith(SEAL_PREFIX):
            return "decision_seal_missing", "routed decision carries no seal; no call made"
        if seal != compute_seal(d):
            return "decision_seal_mismatch", "decision seal does not match its content; forged or tampered; no call made"
        if d.get("absence_claimable") is not False:
            return "decision_invalid", "absence_claimable must be strict false"
        if d.get("decision_id") != decision_id or d.get("task_class") != decl["task_class"] or d.get("target") != GATEWAY_TARGET:
            return "decision_request_mismatch", "decision is not bound to this request"
        exp = mr.parse_utc(d.get("expires_at_utc"))
        if exp is None:
            return "decision_expiry_invalid", "decision has no valid expiry"
        if exp <= self.clock():
            return "decision_expired", f"decision expired at {d.get('expires_at_utc')}; no call made"
        chosen = d.get("chosen_endpoint")
        if not isinstance(chosen, str) or chosen not in by_label or chosen not in chain:
            return "decision_endpoint_not_in_candidate_chain", "decision names an endpoint outside the picked endpoint's declared chain; no call made"
        ep = by_label[chosen]
        if d.get("cost_class") != ep["cost_class"]:
            return "decision_cost_class_mismatch", "decision cost class disagrees with the declaration"
        ld = d.get("ledger_debit")
        if ep["kind"] != "cap_metered" and not (isinstance(ld, dict) and ld.get("cap_pct_debit") in (0, 0.0) and not isinstance(ld.get("cap_pct_debit"), bool)):
            return "decision_debit_invalid", "free/local route must carry a zero cap debit"
        bounds = d.get("applied_bounds")
        if not isinstance(bounds, dict) or not mr.is_strict_int(bounds.get("max_tokens")) or bounds["max_tokens"] < decl["max_tokens"]:
            return "decision_bounds_invalid", "decision bounds do not cover the declared token bound"
        return None

    # ---- live call (bounded, visible attempts)

    def _call(self, decl: dict[str, Any], run: dict[str, Any], ep: dict[str, Any], model: str) -> dict[str, Any] | None:
        key = mr.read_api_key(ep, self.env)
        headers = {"Content-Type": "application/json"}
        if ep.get("api_key_env"):
            if key is None:
                run["outcome"], run["refusal_code"], run["refusal_detail"] = "refused", "key_missing", "API key environment variable is not set"
                run["called_endpoint"] = None
                return None
            headers["Authorization"] = f"Bearer {key}"
        is_external = bool(ep.get("may_train")) or ep.get("kind") == "external_free"
        hist_msgs, hist_stats = self._history_messages(decl, external_target=is_external)
        run["history_privacy"] = hist_stats
        messages = hist_msgs + [{"role": "user", "content": decl["prompt"]}]
        if not self._gate_send(decl, run, ep, model, is_external, messages=messages):
            run["called_endpoint"] = None  # zero POSTs: nothing was called
            return None
        payload = json.dumps({"model": model, "messages": messages, "max_tokens": decl["max_tokens"], "stream": False}, ensure_ascii=False).encode("utf-8")
        timeout = float(decl["timeout_s"] or (300 if ep["kind"] == "local" else 120))
        url = f"{ep['endpoint_url']}/chat/completions"
        policy = mr.endpoint_policy(ep)
        call_s = 0.0
        last_code = "no_attempt"
        parsed: dict[str, Any] | None = None
        for n in range(1, decl["max_attempts"] + 1):
            res = self.transport(HttpRequest(url, policy, method="POST", headers=headers, body=payload, timeout_s=timeout, max_bytes=RESPONSE_MAX_BYTES))
            call_s += res.elapsed_s
            if ep["kind"] == "external_free":
                mr.decrement_local_budget(self.store, ep["label"], now=self.clock())  # failed calls count against the provider cap
            attempt: dict[str, Any] = {"n": n, "status": res.status, "error": res.error, "elapsed_s": round(res.elapsed_s, 3)}
            code: str
            if res.error is not None:
                code = res.error
            elif res.status is not None and not (200 <= res.status < 300):
                code = _provider_error_code(res)
                if res.status == 429:
                    attempt["retry_after_s"] = mr._retry_after(res)
                    run["retry_after_s"] = attempt["retry_after_s"]
                    self.store.probes[ep["label"]] = {"status": "degraded", "reason": "rate_limited", "probed_at_utc": mr.utc_iso(self.clock()),
                                                      "retry_after_s": attempt.get("retry_after_s")}
            else:
                try:
                    parsed = parse_completion(json_loads_strict(res.body.decode("utf-8")))
                except (UnicodeDecodeError, ValueError):
                    parsed = {"ok": False, "reason": "unparseable_response"}
                code = "ok" if parsed.get("ok") else str(parsed.get("reason"))
            attempt["code"] = code
            attempt["gateway_id"] = run.get("gateway_id")
            attempt["actual_model"] = parsed.get("actual_model") if (code == "ok" and parsed is not None) else None
            run["attempts"].append(attempt)
            attempt_row = {
                "record_kind": "post_attempt",
                "run_id": run["run_id"],
                "request_id": run["request_id"],
                "at_utc": mr.utc_iso(self.clock()),
                "date": run["date"],
                "task_class": run["task_class"],
                "data_class": run["data_class"],
                "chosen_endpoint": run["chosen_endpoint"],
                "called_endpoint": ep["label"],
                "gateway_id": run.get("gateway_id"),
                "attempt_n": n,
                "status": res.status,
                "code": code,
                "actual_model": attempt["actual_model"],
                "outcome": "attempt" if n == 1 else "retry_attempt",
            }
            run.setdefault("post_attempt_rows", []).append(attempt_row)
            rec_attempt_fn = getattr(self.recorder, "record_attempt", None)
            if callable(rec_attempt_fn):
                try:
                    rec_attempt_fn(attempt_row)
                    run["attempt_ledger_status"] = "recorded"
                except Exception:  # never mask transport error into silent success
                    attempt["ledger_write_failed"] = True
                    run["attempt_ledger_status"] = "write_failed"
            elif self.recorder is not None:
                attempt["ledger_attempt_missing"] = True
                run["attempt_ledger_status"] = "missing_record_attempt_method"
            last_code = code
            retryable = code in ("timeout", "transport_error", "connect_failed") or (res.status is not None and res.status >= 500 and res.error is None)
            if code == "ok" or not retryable:
                break
        run["post_attempts_count"] = len(run["attempts"])
        run["wall_clock_s"] = round(call_s, 3)
        if last_code != "ok" or parsed is None or not parsed.get("ok"):
            run["outcome"] = "rate_limited" if last_code == "rate_limited" else "failed"
            run["refusal_code"] = last_code
            run["refusal_detail"] = {"rate_limited": "provider returned 429; not retried", "model_not_found": "provider does not know this model id",
                                     "auth_failed": "provider rejected the credentials", "timeout": "call exceeded its time bound"}.get(last_code, last_code)
            return None
        run["outcome"] = "completed"
        if run.get("attempt_ledger_status") in ("missing_record_attempt_method", "write_failed"):
            run["outcome"] = "partial_unledgered_attempt"
            run["refusal_code"] = run["attempt_ledger_status"]
            run["refusal_detail"] = "per-POST attempt ledgering missing or failed; cannot claim clean complete"
        run["prompt_tokens"], run["output_tokens"] = parsed["prompt_tokens"], parsed["output_tokens"]
        run["tool_calls_valid"], run["tool_calls_total"] = parsed["tool_calls_valid"], parsed["tool_calls_total"]
        if parsed["actual_model"] is not None:
            run["actual_model"], run["actual_model_source"] = parsed["actual_model"], "response"
        if ep["kind"] == "external_free":
            actual = run["actual_model"]
            if actual is None:
                run["free_lane_verified"] = False
                run["free_lane_mismatch"] = f"actual_model_absent:{ep['label']}"
            else:
                disc = self.store.models.get(ep["label"])
                fresh = False
                if disc is not None:
                    fetched = mr.parse_utc(disc.get("fetched_at_utc"))
                    max_age = self.registry["settings"]["models_cache_max_age_s"]
                    fresh = fetched is not None and 0 <= (self.clock() - fetched).total_seconds() <= max_age
                if not fresh or disc is None:
                    run["free_lane_verified"] = False
                    run["free_lane_mismatch"] = f"discovery_roster_stale_or_absent:{ep['label']}:{actual}"
                else:
                    allowed_ids = mr.discovered_allowed_ids(disc)
                    ok_gw, gw_err = mr.is_model_allowed_on_endpoint(ep, actual, discovered_ids=allowed_ids)
                    if ok_gw and (actual in allowed_ids or actual == "kilo-auto/free" or actual == "openrouter/free"):
                        run["free_lane_verified"] = True
                        run["free_lane_mismatch"] = None
                    else:
                        run["free_lane_verified"] = False
                        reason = gw_err if not ok_gw else "actual_not_in_free_roster"
                        run["free_lane_mismatch"] = f"{reason}:{ep['label']}:{actual}"
                        run["outcome"] = "demoted_paid_model"
                        run["refusal_code"] = "paid_or_unverified_model_on_free_endpoint"
                        run["refusal_detail"] = f"free endpoint returned model not in discovered free roster ({actual})"
        run["decode_tokens_per_s"] = parsed["decode_tokens_per_s"]
        run["timings_present"], run["usage_present"] = parsed["timings_present"], parsed["usage_present"]
        run["finish_reason"] = parsed["finish_reason"]
        return {"content": parsed["content"], "tool_calls": parsed["tool_calls"], "finish_reason": parsed["finish_reason"], "rendered_as": "text", "applied": False}
