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
from typing import Any
from urllib.parse import urlparse

from ._dashboard_ui import render_dashboard_html as render_dashboard_html
from .approval_store import ApprovalStore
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
    synthesize_and_run,
    triage_ontology_need,
    update_runtime_settings,
)
from .io_guard import ComposeFailure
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
        **kwargs: Any,
    ) -> None:
        self.workspace_root = workspace_root
        self.approval_store = approval_store
        self.settings_registry = settings_registry or SettingsRegistry()
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        del format, args

    def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, html_text: str) -> None:
        raw = html_text.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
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

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            if path in ("/", "/index.html"):
                self._send_html(render_dashboard_html())
                return
            if path == "/api/overview":
                self._send_json(build_overview_payload(self.workspace_root, settings=self.settings_registry))
                return
            if path == "/api/recipes":
                self._send_json(list_recipes(self.workspace_root))
                return
            if path == "/api/recipes/audit":
                self._send_json(get_recipe_audit(self.workspace_root))
                return
            if path == "/api/approvals":
                self._send_json(self.approval_store.load_queue())
                return
            if path == "/api/memory":
                self._send_json(enrich_memory_payload(self.workspace_root, settings=self.settings_registry))
                return
            if path == "/api/settings":
                self._send_json(inspect_runtime_settings(self.settings_registry))
                return
            if path.startswith("/api/harness/"):
                hname = path.removeprefix("/api/harness/").strip("/")
                self._send_json(get_harness_detail(self.workspace_root, hname))
                return
            self._send_json({"status": "error", "reason": f"Unknown route {path!r}"}, status=HTTPStatus.NOT_FOUND)
        except ComposeFailure as exc:
            status = HTTPStatus.NOT_FOUND if exc.operation == "dashboard_harness_detail" else HTTPStatus.BAD_REQUEST
            self._send_json(exc.to_dict(), status=status)

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            body = self._read_json_body()
            if path == "/api/benchmark":
                self._send_json(run_benchmark_query(self.workspace_root, body, settings=self.settings_registry))
                return

            if path == "/api/experiment":
                self._send_json(run_experiment_query(self.workspace_root, body, settings=self.settings_registry))
                return

            if path == "/api/tests/run":
                self._send_json(run_pytest_target(self.workspace_root, str(body.get("target") or "compose")))
                return

            if path == "/api/tests/integrity":
                self._send_json(run_integrity_check(self.workspace_root))
                return

            if path == "/api/memory/record":
                self._send_json(record_memory_episode(self.workspace_root, body))
                return

            if path == "/api/triage":
                self._send_json(triage_ontology_need(str(body.get("query") or ""), self.workspace_root))
                return

            if path == "/api/studio/synthesize-run":
                self._send_json(
                    synthesize_and_run(
                        self.workspace_root,
                        str(body.get("query") or ""),
                        top_k=int(body.get("top_k", 3)),
                        execute=bool(body.get("execute", False)),
                        record_memory=bool(body.get("record_memory", False)),
                        settings=self.settings_registry,
                    )
                )
                return

            if path == "/api/recipes/run":
                self._send_json(
                    run_named_recipe(
                        self.workspace_root,
                        str(body.get("recipe_id") or ""),
                        record_memory=bool(body.get("record_memory", False)),
                        settings=self.settings_registry,
                    )
                )
                return

            if path == "/api/settings":
                self._send_json(update_runtime_settings(self.settings_registry, body))
                return

            if path == "/api/stylometry/analyze":
                self._send_json(run_stylometry_analysis(self.workspace_root, body))
                return

            if path == "/api/approvals/submit":
                call_obj = body.get("call")
                if not isinstance(call_obj, dict):
                    raise ComposeFailure("malformed", "Expected 'call' object in approval submission", operation="dashboard_approval_submit")
                self._send_json(self.approval_store.submit_call(call_obj))
                return

            if path == "/api/approvals/decide":
                call_obj = body.get("call")
                if not isinstance(call_obj, dict):
                    raise ComposeFailure("malformed", "Expected 'call' object in approval request", operation="dashboard_approval")
                self._send_json(
                    self.approval_store.decide_call(
                        call_obj,
                        approved=bool(body.get("approved", False)),
                        reviewer=str(body.get("reviewer") or "operator"),
                    )
                )
                return

            self._send_json({"status": "error", "reason": f"Unknown route {path!r}"}, status=HTTPStatus.NOT_FOUND)
        except ComposeFailure as exc:
            self._send_json(exc.to_dict(), status=HTTPStatus.BAD_REQUEST)


def create_dashboard_server(
    workspace_root: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    approval_store_path: str | Path | None = None,
    settings: SettingsRegistry | None = None,
) -> ThreadingHTTPServer:
    """Create a loopback-confined ThreadingHTTPServer for the testing dashboard."""
    if host not in _LOOPBACK_HOSTS:
        raise ComposeFailure("access", f"Dashboard refuses non-loopback bind host {host!r}; use 127.0.0.1", operation="create_dashboard_server")
    root = Path(workspace_root).resolve()
    store = ApprovalStore(root, store_path=approval_store_path)
    reg = settings or SettingsRegistry.from_env()
    handler_cls = partial(DashboardRequestHandler, workspace_root=root, approval_store=store, settings_registry=reg)
    return ThreadingHTTPServer((host, int(port)), handler_cls)
