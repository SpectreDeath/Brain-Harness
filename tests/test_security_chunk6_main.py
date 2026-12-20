"""Security regression tests for chunk 6 main §A items #6, #7, #9, #12, #16."""

from __future__ import annotations

import ast
import sqlite3
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from harness.plugins.sandbox.subprocess import _build_scrubbed_plugin_env
from harness.services.dock.execution_mixin import _DockExecutionMixin
from harness.services.dock.models import DockBoundaries, DockManifest, DockPermissions, DockProcedure, DockStep
from harness.services.filesystem_git import DefaultFilesystemGitService

# Load database_sql plugin directly
_DB_SQL_MAIN = Path(__file__).resolve().parent.parent / "plugins" / "data_engineering" / "database_sql" / "main.py"


def _load_db_sql() -> object:
    import importlib.util

    spec = importlib.util.spec_from_file_location("database_sql_main_test", _DB_SQL_MAIN)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# --- #6: SQL plugin PRAGMA write bypass ---


@pytest.mark.unit
def test_sql_read_only_blocks_write_pragmas_and_allows_reads(tmp_path: Path) -> None:
    db = tmp_path / "test.db"
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO items (name) VALUES ('alpha')")
    conn.commit()
    conn.close()

    mod = _load_db_sql()
    exec_fn = getattr(mod, "sql_execute_query")

    for bad_sql in (
        "PRAGMA writable_schema = ON",
        "PRAGMA user_version = 99",
        "PRAGMA journal_mode = DELETE",
        "PRAGMA query_only = OFF",
        "PRAGMA unknown_custom_pragma",
        "SELECT 1; DROP TABLE items",
        "ATTACH DATABASE ':memory:' AS other",
    ):
        res = exec_fn(bad_sql, db_path=str(db), read_only=True)
        assert res["status"] == "error", f"Expected read-only block for: {bad_sql}"

    # Read queries and allowlisted read-only PRAGMAs still succeed
    ok_select = exec_fn("SELECT name FROM items", db_path=str(db), read_only=True)
    assert ok_select["status"] == "ok"
    assert ok_select["rows"] == [{"name": "alpha"}]

    ok_pragma = exec_fn("PRAGMA table_info(items)", db_path=str(db), read_only=True)
    assert ok_pragma["status"] == "ok"
    assert ok_pragma["rows_count"] == 2

    # Confirm user_version was untouched
    conn2 = sqlite3.connect(str(db))
    assert conn2.execute("PRAGMA user_version").fetchone()[0] == 0
    conn2.close()


# --- #7: Filesystem/git containment, flag injection, unscoped rollback ---


@pytest.mark.unit
def test_filesystem_git_blocks_escape_flag_and_unscoped_rollback(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    outside = tmp_path / "outside"
    ws.mkdir()
    outside.mkdir()
    secret = outside / "secret.txt"
    secret.write_text("top secret", encoding="utf-8")

    svc = DefaultFilesystemGitService(workspace_root=ws)

    # Path escapes
    assert svc.read_file(str(secret)).status == "error"
    assert svc.read_file("../outside/secret.txt").status == "error"
    assert svc.write_file("../outside/pwn.txt", "x", overwrite=True).status == "error"
    assert not (outside / "pwn.txt").exists()
    assert svc.list_dir("../outside").status == "error"
    assert svc.search_text("secret", "../outside").status == "error"

    # Git flag injection
    assert svc.git_diff(repo_path=".", target="--ext-diff").status == "error"
    assert svc.rollback_transaction(repo_path=".", target_hash="--hard").status == "error"
    assert svc.rollback_transaction(repo_path=".", paths=["--force"]).status == "error"
    assert svc.commit_transaction("msg", repo_path=".", paths=["../outside/secret.txt"]).status == "error"

    # Unscoped rollback refused by default
    unscoped = svc.rollback_transaction(repo_path=".")
    assert unscoped.status == "error"
    assert "Unscoped rollback refused" in (unscoped.error or "")

    # Scope-widening rollback paths refused ('.', glob, pathspec magic)
    for bad_path in (".", "*.py", ":/", ":.", ":!tracked.txt"):
        assert svc.rollback_transaction(repo_path=".", paths=[bad_path]).status == "error", f"Failed to reject {bad_path!r}"
        assert svc.commit_transaction("msg", repo_path=".", paths=[bad_path]).status == "error", f"Commit failed to reject {bad_path!r}"

    # Symlink search leak blocked (service)
    link_file = ws / "leak.txt"
    try:
        link_file.symlink_to(secret)
    except OSError:
        pass
    else:
        s_res = svc.search_text("top secret", search_path=".")
        assert s_res.status == "ok"
        assert s_res.match_count == 0


# --- #9: Env scrubbing by default ---


@pytest.mark.unit
def test_subprocess_env_scrubs_secrets_by_default_and_supports_allowlist() -> None:
    fake_env = {
        "PATH": "/usr/bin",
        "HOME": "/home/user",
        "COMPASS_MODE": "strict",
        "OPENAI_API_KEY": "sk-test-secret",
        "GITHUB_TOKEN": "ghp_test_token",
        "GITHUB_PAT": "pat_123",
        "GH_PAT": "pat_456",
        "PAT": "raw_pat",
        "PASS": "raw_pass",
        "CRED": "raw_cred",
        "BEARER_VAL": "abc",
        "DB_PASS": "pw",
        "MY_PRIVATE": "priv",
        "CERT_BUNDLE": "pem",
        "OTP_SECRET": "123456",
        "MNEMONIC_WORDS": "word",
        "SEED_PHRASE": "seed",
        "WEBHOOK_URL": "https://hooks.example/abc",
        "SLACK_WEBHOOK": "https://hooks.slack.example/x",
        "MONGO_URI": "mongodb://u:p@h/db",
        "MYSQL_URL": "mysql://u:p@h/db",
        "POSTGRES_URL": "postgres://u:p@h/db",
        "RABBITMQ_URL": "amqp://u:p@h/",
        "REDIS_URL": "redis://secret@host",
        "AMQP_URL": "amqp://secret@host",
        "CREDIT_CARD": "4111",
        "CONNECTIONSTRING": "cs",
        "DB_PASSWORD": "pw",
        "AWS_SECRET_ACCESS_KEY": "aws_sec",
        "SESSION_COOKIE": "sess=123",
        "CUSTOM_APP_FLAG": "allowed_only_if_listed",
        "OTHER_HOST_VAR": "hidden_by_default",
    }
    scrubbed = _build_scrubbed_plugin_env(source_env=fake_env)
    assert scrubbed["PATH"] == "/usr/bin"
    assert scrubbed["HOME"] == "/home/user"
    for secret_key in (
        "OPENAI_API_KEY",
        "GITHUB_TOKEN",
        "GITHUB_PAT",
        "GH_PAT",
        "PAT",
        "PASS",
        "CRED",
        "BEARER_VAL",
        "DB_PASS",
        "MY_PRIVATE",
        "CERT_BUNDLE",
        "OTP_SECRET",
        "MNEMONIC_WORDS",
        "SEED_PHRASE",
        "WEBHOOK_URL",
        "SLACK_WEBHOOK",
        "MONGO_URI",
        "MYSQL_URL",
        "POSTGRES_URL",
        "RABBITMQ_URL",
        "REDIS_URL",
        "AMQP_URL",
        "CREDIT_CARD",
        "CONNECTIONSTRING",
        "DB_PASSWORD",
        "AWS_SECRET_ACCESS_KEY",
        "SESSION_COOKIE",
        "CUSTOM_APP_FLAG",
        "OTHER_HOST_VAR",
    ):
        assert secret_key not in scrubbed, f"{secret_key} leaked in default plugin env"

    # Dock scrub seam shares exact parity with _is_secret_env_key
    from harness.services.dock.safety import _build_scrubbed_env as dock_scrub

    with patch.dict("os.environ", {"GH_PAT": "x", "SLACK_WEBHOOK": "y", "MONGO_URI": "z"}, clear=False):
        dock_env = dock_scrub(Path("."))
        assert "GH_PAT" not in dock_env
        assert "SLACK_WEBHOOK" not in dock_env
        assert "MONGO_URI" not in dock_env

    # Non-secret words containing PASS/CRED do not false-positive when allowlisted
    with_compass = _build_scrubbed_plugin_env(env_allowlist=["COMPASS_MODE"], source_env=fake_env)
    assert with_compass["COMPASS_MODE"] == "strict"

    # VenvExecutor & SandboxExecutorFactory normalize string env_allowlist without char-splitting
    from harness.plugins.sandbox.venv import VenvExecutor

    ve = VenvExecutor(plugin_dir=Path("."), env_allowlist="CUSTOM_APP_FLAG")
    assert ve._env_allowlist == ("CUSTOM_APP_FLAG",)

    with_allow = _build_scrubbed_plugin_env(env_allowlist=["CUSTOM_APP_FLAG"], source_env=fake_env)
    assert with_allow["CUSTOM_APP_FLAG"] == "allowed_only_if_listed"
    assert "GITHUB_TOKEN" not in with_allow

    # String allowlist must not split into single characters
    with_str_allow = _build_scrubbed_plugin_env(env_allowlist="CUSTOM_APP_FLAG", source_env=fake_env)
    assert with_str_allow["CUSTOM_APP_FLAG"] == "allowed_only_if_listed"
    assert "PATH" in with_str_allow
    assert "GITHUB_TOKEN" not in with_str_allow


# --- #12: Dock hook shell=False blocks metacharacter injection ---


@pytest.mark.unit
def test_dock_exec_uses_shell_false_and_blocks_metacharacter_injection(tmp_path: Path) -> None:
    sentinel = tmp_path / "injected.txt"
    exe = Path(sys.executable).as_posix()
    cmd = f'{exe} -c "import sys; print(sys.argv[1])" "ok;touch {sentinel.as_posix()}"'
    step = DockStep(command=cmd, workdir=".", shell=True)
    manifest = DockManifest(
        name="test-dock",
        description="test",
        declared=True,
        manifest_path=tmp_path / "dock.yaml",
        sha256="abc123",
        permissions=DockPermissions(run=True),
        tools={},
        boundaries=DockBoundaries(),
        entrypoints={"check": DockProcedure(name="check", steps=[step])},
    )

    class _Runner(_DockExecutionMixin):
        def _load_records(self) -> dict[str, dict[str, object]]:
            return {
                "test-dock": {
                    "repo_path": str(tmp_path),
                    "approved": True,
                    "approved_sha256": "abc123",
                }
            }

        def _resolve_stored_repo_path(self, raw_repo_path: str) -> Path:
            return Path(raw_repo_path)

        def inspect(self, repo_or_path: str | Path) -> DockManifest:
            return manifest

    with patch("harness.services.dock.execution_mixin.subprocess.run", wraps=subprocess.run) as spy:
        res = _Runner()._run_procedure("test-dock", "check")
        assert spy.called
        assert spy.call_args.kwargs.get("shell") is False
        assert spy.call_args.kwargs.get("timeout") is not None
    assert not sentinel.exists()
    assert res.steps[0].success is True


# --- #16: Zero unbounded sync subprocess calls in src/harness ---


@pytest.mark.unit
def test_git_diff_preserves_revision_semantics(tmp_path: Path) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=tmp_path, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp_path, capture_output=True, check=True)
    (tmp_path / "f.txt").write_text("v1\n", encoding="utf-8")
    subprocess.run(["git", "add", "f.txt"], cwd=tmp_path, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "c1"], cwd=tmp_path, capture_output=True, check=True)
    (tmp_path / "f.txt").write_text("v2\n", encoding="utf-8")
    subprocess.run(["git", "add", "f.txt"], cwd=tmp_path, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "c2"], cwd=tmp_path, capture_output=True, check=True)

    svc = DefaultFilesystemGitService(workspace_root=tmp_path)
    diff_res = svc.git_diff(repo_path=".", target="HEAD~1")
    assert diff_res.status == "ok"
    assert "-v1" in diff_res.diff
    assert "+v2" in diff_res.diff


@pytest.mark.unit
def test_mixed_tracked_and_untracked_rollback_restores_both(tmp_path: Path) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=tmp_path, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp_path, capture_output=True, check=True)
    tracked = tmp_path / "tracked.txt"
    tracked.write_text("orig\n", encoding="utf-8")
    subprocess.run(["git", "add", "tracked.txt"], cwd=tmp_path, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, capture_output=True, check=True)

    tracked.write_text("dirty\n", encoding="utf-8")
    untracked = tmp_path / "untracked.txt"
    untracked.write_text("temp\n", encoding="utf-8")

    svc = DefaultFilesystemGitService(workspace_root=tmp_path)
    rb = svc.rollback_transaction(".", paths=["tracked.txt", "untracked.txt"], allow_untracked_clean=True)
    assert rb.status == "ok", rb.error
    assert tracked.read_text(encoding="utf-8") == "orig\n"
    assert not untracked.exists()
    assert svc.git_diff(repo_path=".", target="nonexistent_ref_xyz").status == "error"

    # Non-canonical paths (./tracked.txt, sub/../tracked.txt, absolute in-repo) restore cleanly
    sub = tmp_path / "sub"
    sub.mkdir()
    for form in ("./tracked.txt", "sub/../tracked.txt", str(tracked)):
        tracked.write_text("dirty2\n", encoding="utf-8")
        res = svc.rollback_transaction(".", paths=[form], allow_untracked_clean=True)
        assert res.status == "ok", f"{form}: {res.error}"
        assert tracked.read_text(encoding="utf-8") == "orig\n", f"{form} left tracked dirty"

    # Directory pathspec refused
    assert svc.rollback_transaction(".", paths=["sub"]).status == "error"

    # Staged deletion restored
    subprocess.run(["git", "rm", "tracked.txt"], cwd=tmp_path, capture_output=True, check=True)
    assert not tracked.exists()
    rb_del = svc.rollback_transaction(".", paths=["tracked.txt"])
    assert rb_del.status == "ok", rb_del.error
    assert tracked.exists() and tracked.read_text(encoding="utf-8") == "orig\n"

    # Non-ASCII filename ('café.txt') and space filename restored cleanly via -z
    cafe = tmp_path / "café.txt"
    cafe.write_text("cafe-orig\n", encoding="utf-8")
    spaced = tmp_path / "two words.txt"
    spaced.write_text("space-orig\n", encoding="utf-8")
    subprocess.run(["git", "add", "café.txt", "two words.txt"], cwd=tmp_path, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "unicode"], cwd=tmp_path, capture_output=True, check=True)
    cafe.write_text("cafe-dirty\n", encoding="utf-8")
    spaced.write_text("space-dirty\n", encoding="utf-8")
    rb_uni = svc.rollback_transaction(".", paths=["café.txt", "two words.txt"])
    assert rb_uni.status == "ok", rb_uni.error
    assert cafe.read_text(encoding="utf-8") == "cafe-orig\n"
    assert spaced.read_text(encoding="utf-8") == "space-orig\n"

    # Untracked symlink pointing to a tracked file must not widen scope to restore the target
    tracked.write_text("keep-dirty\n", encoding="utf-8")
    sym_to_tracked = tmp_path / "sym_tracked"
    try:
        sym_to_tracked.symlink_to(tracked)
    except OSError:
        pass
    else:
        rb_sym = svc.rollback_transaction(".", paths=["sym_tracked"], allow_untracked_clean=True)
        assert rb_sym.status == "ok", rb_sym.error
        assert not sym_to_tracked.exists()
        assert tracked.read_text(encoding="utf-8") == "keep-dirty\n"

    # Staged-new file unstaged and removed cleanly when allow_untracked_clean=True
    staged_new = tmp_path / "newfile.txt"
    staged_new.write_text("new\n", encoding="utf-8")
    subprocess.run(["git", "add", "newfile.txt"], cwd=tmp_path, capture_output=True, check=True)
    rb_new = svc.rollback_transaction(".", paths=["newfile.txt"], allow_untracked_clean=True)
    assert rb_new.status == "ok", rb_new.error
    assert not staged_new.exists()


@pytest.mark.unit
def test_plugin_git_diff_parity_for_ranges_and_nonexistent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from plugins.software_engineering.filesystem_git.main import git_diff as plugin_git_diff

    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=tmp_path, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp_path, capture_output=True, check=True)
    (tmp_path / "f.txt").write_text("v1\n", encoding="utf-8")
    subprocess.run(["git", "add", "f.txt"], cwd=tmp_path, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "c1"], cwd=tmp_path, capture_output=True, check=True)
    (tmp_path / "f.txt").write_text("v2\n", encoding="utf-8")
    subprocess.run(["git", "add", "f.txt"], cwd=tmp_path, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "c2"], cwd=tmp_path, capture_output=True, check=True)

    r_ok = plugin_git_diff(".", target="HEAD~1..HEAD")
    assert r_ok["status"] == "ok" and "-v1" in r_ok["diff"] and "+v2" in r_ok["diff"]
    assert plugin_git_diff(".", target="nonexistent_ref_xyz")["status"] == "error"
    assert plugin_git_diff(".", target=":/")["status"] == "error"


@pytest.mark.unit
def test_all_sync_subprocess_calls_in_src_harness_and_plugins_have_timeout() -> None:
    """Static AST check for missing/None/inf timeout= on sync subprocess calls and os.system/os.popen.

    Honest limits: this syntactic gate does not resolve dynamic variable values,
    ``getattr()`` indirection, star-imports, or ``Popen`` lifecycle across functions.
    """
    repo_root = Path(__file__).resolve().parent.parent
    sync_names = {"run", "check_output", "check_call", "call"}
    banned_sp_names = {"getoutput", "getstatusoutput"}
    banned_os_names = {"system", "popen"}
    missing: list[str] = []
    for base in (repo_root / "src" / "harness", repo_root / "plugins"):
        for p in sorted(base.rglob("*.py")):
            if "external" in p.parts:
                continue
            tree = ast.parse(p.read_text(encoding="utf-8", errors="ignore"), filename=str(p))
            sp_aliases: set[str] = set()
            os_aliases: set[str] = set()
            direct_sp: set[str] = set()
            direct_banned_sp: set[str] = set()
            direct_banned_os: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "subprocess":
                            sp_aliases.add(alias.asname or "subprocess")
                        elif alias.name == "os":
                            os_aliases.add(alias.asname or "os")
                elif isinstance(node, ast.ImportFrom) and node.module == "subprocess":
                    for alias in node.names:
                        if alias.name in sync_names:
                            direct_sp.add(alias.asname or alias.name)
                        elif alias.name in banned_sp_names:
                            direct_banned_sp.add(alias.asname or alias.name)
                elif isinstance(node, ast.ImportFrom) and node.module == "os":
                    for alias in node.names:
                        if alias.name in banned_os_names:
                            direct_banned_os.add(alias.asname or alias.name)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                is_sp_call = (
                    isinstance(node.func, ast.Attribute)
                    and node.func.attr in sync_names
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id in sp_aliases
                ) or (isinstance(node.func, ast.Name) and node.func.id in direct_sp)
                if is_sp_call:
                    to_kw = next((kw for kw in node.keywords if kw.arg == "timeout"), None)
                    bad_val = (
                        to_kw is None
                        or (isinstance(to_kw.value, ast.Constant) and to_kw.value.value is None)
                        or (
                            isinstance(to_kw.value, ast.Call)
                            and isinstance(to_kw.value.func, ast.Name)
                            and to_kw.value.func.id == "float"
                            and to_kw.value.args
                            and isinstance(to_kw.value.args[0], ast.Constant)
                            and str(to_kw.value.args[0].value).lower() == "inf"
                        )
                    )
                    if bad_val:
                        missing.append(f"{p.relative_to(repo_root).as_posix()}:{node.lineno}")
                is_banned_sp = (
                    isinstance(node.func, ast.Attribute)
                    and node.func.attr in banned_sp_names
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id in sp_aliases
                ) or (isinstance(node.func, ast.Name) and node.func.id in direct_banned_sp)
                is_banned_os = (
                    isinstance(node.func, ast.Attribute)
                    and node.func.attr in banned_os_names
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id in os_aliases
                ) or (isinstance(node.func, ast.Name) and node.func.id in direct_banned_os)
                if is_banned_sp or is_banned_os:
                    missing.append(f"banned_shell_exec {p.relative_to(repo_root).as_posix()}:{node.lineno}")
    assert not missing, f"Unbounded subprocess/os.system/os.popen calls: {missing}"
