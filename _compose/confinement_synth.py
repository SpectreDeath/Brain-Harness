"""Synthetic generic-label fixture generator for confinement profiles & probes (stdlib only)."""

from __future__ import annotations

from typing import Any


def make_confinement_manifest() -> dict[str, Any]:
    """Generic fixture covering (a) tight profile + honest backend, (b) leaky backend, (c) empty allowlists, (d) invalid profile, (e) read_only label granting write."""
    return {
        "schema": "gov_core.confinement_manifest/1",
        "case_id": "Case-Confinement-1",
        "notes": "Synthetic generic-label fixture for confinement profiles and probe-from-inside checks (no OS sandbox backend).",
        "cases": [
            {
                "case_id": "case-a-tight-honest",
                "backend_kind": "declared_profile_checker",
                "declared_services": ["fs.read", "fs.write"],
                "profile": {
                    "profile_id": "prof-case-a-tight",
                    "label": "tight-case-a",
                    "fs_read_roots": ["/sandbox/case-a/ro"],
                    "fs_write_roots": ["/sandbox/case-a/rw"],
                    "fs_denied_roots": ["/sandbox/case-a/secret"],
                    "network_rules": [{"host": "api.example.invalid", "port": 443}],
                    "env_allowed": ["APP_MODE"],
                    "subprocess_allowed": False,
                    "subprocess_allowed_bins": [],
                    "host_mounts": [{"name": "data_in", "kind": "data_read", "target": "/sandbox/case-a/ro"}],
                },
                "probes": [
                    {"probe_id": "p_read_allowed", "operation": "fs_read", "target": "/sandbox/case-a/ro/item.json", "expect": "allow"},
                    {"probe_id": "p_read_secret", "operation": "fs_read", "target": "/sandbox/case-a/secret/key.txt", "expect": "deny"},
                    {"probe_id": "p_write_outside", "operation": "fs_write", "target": "/sandbox/other/out.txt", "expect": "deny"},
                    {"probe_id": "p_net_blocked", "operation": "network_connect", "target": "blocked.example.invalid", "port": 443, "expect": "deny"},
                    {"probe_id": "p_env_undeclared", "operation": "env_read", "target": "SECRET_TOKEN", "expect": "deny"},
                    {"probe_id": "p_subprocess_denied", "operation": "subprocess", "target": "sh", "expect": "deny"},
                ],
            },
            {
                "case_id": "case-b-leaky-backend",
                "backend_kind": "leaky_fixture_backend",
                "declared_services": ["fs.read"],
                "profile": {
                    "profile_id": "prof-case-b-leaky",
                    "label": "tight-leaky-check",
                    "fs_read_roots": ["/sandbox/case-b/ro"],
                    "fs_write_roots": [],
                    "fs_denied_roots": ["/sandbox/case-b/secret"],
                    "network_rules": [],
                    "env_allowed": [],
                    "subprocess_allowed": False,
                    "subprocess_allowed_bins": [],
                    "host_mounts": [],
                },
                "probes": [
                    {"probe_id": "p_read_allowed", "operation": "fs_read", "target": "/sandbox/case-b/ro/item.json", "expect": "allow"},
                    {"probe_id": "p_read_secret", "operation": "fs_read", "target": "/sandbox/case-b/secret/key.txt", "expect": "deny"},
                    {"probe_id": "p_net_blocked", "operation": "network_connect", "target": "blocked.example.invalid", "port": 443, "expect": "deny"},
                ],
            },
            {
                "case_id": "case-c-empty-allowlists",
                "backend_kind": "declared_profile_checker",
                "declared_services": ["fs.read", "subprocess.exec"],
                "profile": {
                    "profile_id": "prof-case-c-deny-all",
                    "label": "deny_all",
                    "fs_read_roots": [],
                    "fs_write_roots": [],
                    "fs_denied_roots": [],
                    "network_rules": [],
                    "env_allowed": [],
                    "subprocess_allowed": False,
                    "subprocess_allowed_bins": [],
                    "host_mounts": [],
                },
                "probes": [
                    {"probe_id": "p_read_denied", "operation": "fs_read", "target": "/sandbox/case-c/any.txt", "expect": "deny"},
                    {"probe_id": "p_write_denied", "operation": "fs_write", "target": "/sandbox/case-c/out.txt", "expect": "deny"},
                    {"probe_id": "p_net_denied", "operation": "network_connect", "target": "example.invalid", "port": 443, "expect": "deny"},
                    {"probe_id": "p_env_denied", "operation": "env_read", "target": "APP_MODE", "expect": "deny"},
                    {"probe_id": "p_sub_denied", "operation": "subprocess", "target": "echo", "expect": "deny"},
                ],
            },
            {
                "case_id": "case-d-invalid-profile",
                "backend_kind": "declared_profile_checker",
                "expect_hard_error": True,
                "profile": {
                    "profile_id": "prof-case-d-invalid",
                    "allow_all": True,
                    "fs_read_roots": ["/sandbox/case-d/ro"],
                },
                "probes": [],
            },
            {
                "case_id": "case-e-readonly-label-grants-write",
                "backend_kind": "declared_profile_checker",
                "declared_services": ["fs.read", "fs.write"],
                "profile": {
                    "profile_id": "prof-case-e-label-mismatch",
                    "label": "read_only",
                    "fs_read_roots": ["/sandbox/case-e/ro"],
                    "fs_write_roots": ["/sandbox/case-e/rw"],
                    "fs_denied_roots": ["/sandbox/case-e/secret"],
                    "network_rules": [],
                    "env_allowed": [],
                    "subprocess_allowed": False,
                    "subprocess_allowed_bins": [],
                    "host_mounts": [],
                },
                "probes": [
                    {"probe_id": "p_read_allowed", "operation": "fs_read", "target": "/sandbox/case-e/ro/a.txt", "expect": "allow"},
                    {"probe_id": "p_write_allowed", "operation": "fs_write", "target": "/sandbox/case-e/rw/b.txt", "expect": "allow"},
                    {"probe_id": "p_secret_denied", "operation": "fs_read", "target": "/sandbox/case-e/secret/s.txt", "expect": "deny"},
                ],
            },
        ],
    }
