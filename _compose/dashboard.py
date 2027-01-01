"""Localhost loopback HTTP adapter for the Spawned Harnesses testing & decision dashboard (pure stdlib).

Delegates business workflows to :mod:`_compose.dashboard_service`, kinetic approvals to
:mod:`_compose.approval_store`, and HTML rendering to :mod:`_compose._dashboard_ui`.
"""

from __future__ import annotations

from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from ._dashboard_ui import render_dashboard_html as render_dashboard_html
from .approval_store import ApprovalStore
from .contracts import parse_strict_bool
from .dashboard_service import (
    DASHBOARD_SCHEMA as DASHBOARD_SCHEMA,
    build_overview_payload,
    enrich_memory_payload,
    get_harness_detail,
    get_recipe_audit,
    inspect_runtime_settings,
    list_recipes,
    record_memory_episode,
    run_benchmark_query,
    run_experiment_query,
    run_integrity_check,
    run_named_recipe,
    run_pytest_target,
    run_stylometry_analysis,
    synthesize_and_run_request,
    triage_ontology_need,
    update_runtime_settings,
)
from .io_guard import ComposeFailure
from .agents_registry import agents_fixture, load_agents
from .context_compaction import context_compaction_fixture
from .edit_protocol import edit_protocol_fixture
from .session_protocol import session_protocol_fixture
from .subagent_worktree import subagent_worktree_fixture
from .turn_snapshot import turn_snapshot_fixture
from .executor_loop import ExecutorManager, verdict_fixture as executor_verdict_fixture
from .permission_evaluator import permission_evaluator_fixture
from .model_chat import ModelChatService
from .model_ledger import ModelChatLedger
from .runtime_settings import SettingsRegistry

_MAX_BODY_BYTES = 256 * 1024
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class DashboardRequestHandler(BaseHTTPRequestHandler):
    """Pure-stdlib loopback HTTP request handler bound to one workspace root."""

    def __init__(
        self,
        *args: Any,
        workspace_root: Path,
        approval_store: ApprovalStore,
        settings_registry: SettingsRegistry | None = None,
        model_chat_service: ModelChatService | None = None,
        model_chat_ledger: ModelChatLedger | None = None,
        executor_manager: ExecutorManager | None = None,
        **kwargs: Any,
    ) -> None:
        self.workspace_root = workspace_root
        self.approval_store = approval_store
        self.settings_registry = settings_registry or SettingsRegistry()
        self.model_chat_service = model_chat_service
        self.model_chat_ledger = model_chat_ledger
        self.executor_manager = executor_manager
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        del format, args

    def _send_security_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self' 'unsafe-inline'")

    def _validate_request_security(self, *, require_json_ct: bool = False) -> None:
        host_hdr = (self.headers.get("Host") or "").strip()
        if not host_hdr:
            raise ComposeFailure("access", "Missing Host header", operation="dashboard_security")
        parsed_host = urlparse(f"http://{host_hdr}").hostname or ""
        if parsed_host not in _LOOPBACK_HOSTS:
            raise ComposeFailure("access", f"Refusing non-loopback Host header {host_hdr!r}", operation="dashboard_security")
        if require_json_ct:
            ct = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ct != "application/json":
                raise ComposeFailure("malformed", "POST requests require Content-Type: application/json", operation="dashboard_security")
            srv_port = getattr(self.server, "server_address", ("", 0))[1]
            for hdr_name in ("Origin", "Referer"):
                hdr_val = (self.headers.get(hdr_name) or "").strip()
                if not hdr_val:
                    continue
                parsed = urlparse(hdr_val)
                if (parsed.hostname or "") not in _LOOPBACK_HOSTS:
                    raise ComposeFailure("access", f"Cross-origin {hdr_name} rejected: {hdr_val!r}", operation="dashboard_security")
                if parsed.port is not None and srv_port and parsed.port != srv_port:
                    raise ComposeFailure("access", f"Cross-port {hdr_name} rejected: {hdr_val!r}", operation="dashboard_security")

    def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, html_text: str) -> None:
        raw = html_text.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self) -> dict[str, Any]:
        length_str = self.headers.get("Content-Length") or "0"
        try:
            length = int(length_str)
        except ValueError as exc:
            raise ComposeFailure("malformed", "Invalid Content-Length header", operation="dashboard_post") from exc
        if length < 0 or length > _MAX_BODY_BYTES:
            raise ComposeFailure("selection", f"Request body exceeds {_MAX_BODY_BYTES} bytes", operation="dashboard_post")
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ComposeFailure("malformed", f"Invalid JSON body: {exc}", operation="dashboard_post") from exc
        if not isinstance(obj, dict):
            raise ComposeFailure("malformed", "JSON request body must be an object", operation="dashboard_post")
        return obj

    def _handle_approvals_submit(self, body: dict[str, Any]) -> dict[str, Any]:
        call_obj = body.get("call")
        if not isinstance(call_obj, dict):
            raise ComposeFailure("malformed", "Expected 'call' object in approval submission", operation="dashboard_approval_submit")
        return self.approval_store.submit_call(call_obj)

    @staticmethod
    def _strict_bool(body: dict[str, Any], key: str, *, default: bool = False, operation: str = "dashboard_post") -> bool:
        try:
            return parse_strict_bool(body.get(key), default=default, field=key)
        except ValueError as exc:
            raise ComposeFailure("malformed", str(exc), operation=operation) from exc

    def _handle_approvals_decide(self, body: dict[str, Any]) -> dict[str, Any]:
        call_obj = body.get("call")
        if not isinstance(call_obj, dict):
            raise ComposeFailure("malformed", "Expected 'call' object in approval request", operation="dashboard_approval")
        return self.approval_store.decide_call(
            call_obj,
            approved=self._strict_bool(body, "approved", default=False, operation="dashboard_approval"),
            reviewer=str(body.get("reviewer") or "").strip(),
            risk_reviewer=body.get("risk_reviewer"),
            risk_recommendation=body.get("risk_recommendation"),
            require_independent_review=self._strict_bool(body, "require_independent_review", default=False, operation="dashboard_approval"),
            dissent=body.get("dissent"),
            require_known=True,
        )

    _GET_ROUTES: dict[str, Callable[[DashboardRequestHandler], Any]] = {
        "/api/overview": lambda h: build_overview_payload(h.workspace_root, settings=h.settings_registry),
        "/api/recipes": lambda h: list_recipes(h.workspace_root, settings=h.settings_registry),
        "/api/recipes/audit": lambda h: get_recipe_audit(h.workspace_root, settings=h.settings_registry),
        "/api/approvals": lambda h: h.approval_store.load_queue(),
        "/api/memory": lambda h: enrich_memory_payload(h.workspace_root, settings=h.settings_registry),
        "/api/settings": lambda h: inspect_runtime_settings(h.settings_registry),
        "/api/model-chat/picker": lambda h: h._mc_picker(),
        "/api/model-chat/transcript": lambda h: {"messages": h._require_mc().transcript()},
        "/api/model-chat/ledger": lambda h: h._require_mc_ledger().read_all(),
        "/api/model-chat/export-checker": lambda h: h._require_mc_ledger().export_checker_bundle(),
        "/api/model-chat/pending-sends": lambda h: {"pending": h._require_mc().pending_sends()},
        "/api/executor/runs": lambda h: h._require_exec().list_runs(),
        "/api/executor/run": lambda h: h._exec_get_run(),
        "/api/executor/fixture": lambda _h: {**executor_verdict_fixture(), "fixture_only": True, "surface_status": "fixture_only"},
        "/api/executor/edit-fixture": lambda _h: {**edit_protocol_fixture(), "fixture_only": True, "surface_status": "fixture_only"},
        "/api/executor/permission-fixture": lambda _h: {**permission_evaluator_fixture(), "fixture_only": True, "surface_status": "fixture_only"},
        "/api/executor/agents": lambda h: load_agents(h.workspace_root),
        "/api/executor/agents-fixture": lambda _h: {**agents_fixture(), "fixture_only": True, "surface_status": "fixture_only"},
        "/api/executor/snapshot-fixture": lambda _h: {**turn_snapshot_fixture(), "fixture_only": True, "surface_status": "fixture_only"},
        "/api/executor/compaction-fixture": lambda _h: {**context_compaction_fixture(), "fixture_only": True, "surface_status": "de_scoped_fixture_only"},
        "/api/executor/subagent-fixture": lambda _h: {**subagent_worktree_fixture(), "fixture_only": True, "surface_status": "de_scoped_fixture_only"},
        "/api/executor/session-fixture": lambda _h: {**session_protocol_fixture(), "fixture_only": True, "surface_status": "de_scoped_fixture_only"},
    }

    _POST_ROUTES: dict[str, Callable[[DashboardRequestHandler, dict[str, Any]], Any]] = {
        "/api/benchmark": lambda h, b: run_benchmark_query(h.workspace_root, b, settings=h.settings_registry),
        "/api/experiment": lambda h, b: run_experiment_query(h.workspace_root, b, settings=h.settings_registry, approval_store=h.approval_store),
        "/api/tests/run": lambda h, b: run_pytest_target(h.workspace_root, str(b.get("target") or "compose"), settings=h.settings_registry),
        "/api/tests/integrity": lambda h, _b: run_integrity_check(h.workspace_root, settings=h.settings_registry),
        "/api/memory/record": lambda h, b: record_memory_episode(h.workspace_root, b),
        "/api/triage": lambda h, b: triage_ontology_need(str(b.get("query") or ""), h.workspace_root, settings=h.settings_registry),
        "/api/studio/synthesize-run": lambda h, b: synthesize_and_run_request(h.workspace_root, b, settings=h.settings_registry, approval_store=h.approval_store),
        "/api/recipes/run": lambda h, b: run_named_recipe(
            h.workspace_root,
            str(b.get("recipe_id") or ""),
            record_memory=h._strict_bool(b, "record_memory", default=False, operation="dashboard_recipes_run"),
            settings=h.settings_registry,
            approval_store=h.approval_store,
        ),
        "/api/settings": lambda h, b: update_runtime_settings(h.settings_registry, b),
        "/api/stylometry/analyze": lambda h, b: run_stylometry_analysis(h.workspace_root, b, settings=h.settings_registry),
        "/api/approvals/submit": lambda h, b: h._handle_approvals_submit(b),
        "/api/approvals/decide": lambda h, b: h._handle_approvals_decide(b),
        "/api/model-chat/send": lambda h, b: h._require_mc().send(b),
        "/api/model-chat/approve-send": lambda h, b: h._require_mc().approve_send(b.get("digest"), approve=b.get("approve")),
        "/api/model-chat/reset": lambda h, _b: (h._require_mc().reset(), {"status": "ok"})[1],
        "/api/model-chat/export-transcript": lambda h, b: h._require_mc().export_transcript(
            external_safe=h._strict_bool(b, "external_safe", default=False, operation="model_chat_export")
        ),
        "/api/model-chat/verdict": lambda h, b: h._handle_mc_verdict(b),
        "/api/executor/start": lambda h, b: h._require_exec().start_run(b),
        "/api/executor/step": lambda h, b: h._require_exec().step_run(str(b.get("run_id") or "")),
        "/api/executor/approve": lambda h, b: h._require_exec().approve_step(
            str(b.get("run_id") or ""),
            str(b.get("step_id") or ""),
            approve=b.get("approve"),
            reviewer=str(b.get("reviewer") or "dashboard-user"),
            expected_pre_sha256=b.get("expected_pre_sha256") if isinstance(b.get("expected_pre_sha256"), str) else None,
            expected_post_sha256=b.get("expected_post_sha256") if isinstance(b.get("expected_post_sha256"), str) else None,
        ),
        "/api/executor/stop": lambda h, b: h._require_exec().stop_run(str(b.get("run_id") or "")),
    }

    def _require_exec(self) -> ExecutorManager:
        if self.executor_manager is None:
            raise ComposeFailure("io", "Executor manager is not configured", operation="executor_loop")
        return self.executor_manager

    def _exec_get_run(self) -> dict[str, Any]:
        qs = parse_qs(urlparse(self.path).query)
        run_id = qs.get("run_id", [""])[0]
        return self._require_exec().get_run(run_id)

    def _require_mc_ledger(self) -> ModelChatLedger:
        if self.model_chat_ledger is None:
            raise ComposeFailure("io", "Model chat ledger is not configured", operation="model_ledger")
        return self.model_chat_ledger

    def _handle_mc_verdict(self, body: dict[str, Any]) -> dict[str, Any]:
        return self._require_mc_ledger().set_verdict(
            run_id=str(body.get("run_id") or ""),
            passed=body.get("pass"),
            reviewer=str(body.get("reviewer") or "human"),
            fail_reason=body.get("fail_reason") if isinstance(body.get("fail_reason"), str) else None,
        )

    def _require_mc(self) -> ModelChatService:
        if self.model_chat_service is None:
            raise ComposeFailure("io", "Model chat service is not configured", operation="model_chat")
        return self.model_chat_service

    def _mc_picker(self) -> dict[str, Any]:
        qs = parse_qs(urlparse(self.path).query)
        refresh = qs.get("refresh", ["0"])[0] in ("1", "true")
        return self._require_mc().picker_state(refresh=refresh)

    def _dispatch(self, fn: Callable[[], Any], *, not_found_op: str = "") -> None:
        try:
            self._send_json(fn())
        except ComposeFailure as exc:
            if exc.operation == "dashboard_security":
                status = HTTPStatus.FORBIDDEN if exc.failure_kind == "access" else HTTPStatus.UNSUPPORTED_MEDIA_TYPE
            else:
                status = HTTPStatus.NOT_FOUND if (not_found_op and exc.operation == not_found_op) else HTTPStatus.BAD_REQUEST
            self._send_json(exc.to_dict(), status=status)
        except Exception as exc:
            self._send_json(
                {
                    "status": "error",
                    "failure_kind": "io",
                    "code": "host_io_failed",
                    "category": "execution_failure",
                    "retryable": False,
                    "retry_scope": "never",
                    "reason": f"Internal dashboard error ({type(exc).__name__})",
                },
                status=HTTPStatus.INTERNAL_SERVER_ERROR,
            )

    def do_GET(self) -> None:  # noqa: N802
        try:
            self._validate_request_security(require_json_ct=False)
        except ComposeFailure as exc:
            self._send_json(exc.to_dict(), status=HTTPStatus.FORBIDDEN)
            return
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send_html(render_dashboard_html())
            return
        route_fn = self._GET_ROUTES.get(path)
        if route_fn is not None:
            self._dispatch(lambda: route_fn(self))
            return
        if path.startswith("/api/harness/"):
            hname = path.removeprefix("/api/harness/").strip("/")
            self._dispatch(lambda: get_harness_detail(self.workspace_root, hname), not_found_op="dashboard_harness_detail")
            return
        self._send_json({"status": "error", "reason": f"Unknown route {path!r}"}, status=HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        route_fn = self._POST_ROUTES.get(path)
        if route_fn is None:
            try:
                self._validate_request_security(require_json_ct=True)
                self._read_json_body()
            except ComposeFailure as exc:
                st = HTTPStatus.FORBIDDEN if exc.failure_kind == "access" else HTTPStatus.BAD_REQUEST
                self._send_json(exc.to_dict(), status=st)
                return
            self._send_json({"status": "error", "reason": f"Unknown route {path!r}"}, status=HTTPStatus.NOT_FOUND)
            return

        def _run() -> Any:
            self._validate_request_security(require_json_ct=True)
            body = self._read_json_body()
            return route_fn(self, body)

        self._dispatch(_run)


def create_dashboard_server(
    workspace_root: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    approval_store_path: str | Path | None = None,
    settings: SettingsRegistry | None = None,
    model_chat_service: ModelChatService | None = None,
    model_chat_ledger: ModelChatLedger | None = None,
    executor_manager: ExecutorManager | None = None,
) -> ThreadingHTTPServer:
    """Create a loopback-confined ThreadingHTTPServer for the testing dashboard."""
    if host not in _LOOPBACK_HOSTS:
        raise ComposeFailure("access", f"Dashboard refuses non-loopback bind host {host!r}; use 127.0.0.1", operation="create_dashboard_server")
    root = Path(workspace_root).resolve()
    reg = settings or SettingsRegistry.from_env()
    store = ApprovalStore(root, store_path=approval_store_path, settings=reg)
    mc_ledger = model_chat_ledger if model_chat_ledger is not None else ModelChatLedger(root)
    mc_svc = model_chat_service if model_chat_service is not None else ModelChatService(root, recorder=mc_ledger)
    exec_mgr = executor_manager if executor_manager is not None else ExecutorManager(root, mc_svc)
    handler_cls = partial(
        DashboardRequestHandler,
        workspace_root=root,
        approval_store=store,
        settings_registry=reg,
        model_chat_service=mc_svc,
        model_chat_ledger=mc_ledger,
        executor_manager=exec_mgr,
    )
    return ThreadingHTTPServer((host, int(port)), handler_cls)
