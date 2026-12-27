"""Synthetic generic-label fixture generator for t3os #6 listening-port exposure audit."""

from __future__ import annotations

from typing import Any

from _compose import port_exposure_audit as pe

AS_OF_UTC = "2026-12-27T12:00:00Z"
T_OK = "2026-12-27T11:50:00Z"
T_STALE = "2026-12-20T00:00:00Z"


def make_port_exposure_audit_manifest() -> dict[str, Any]:
    """Generic synthetic fixture covering exposure_allowlisted_verified, lan_trust_exposure_noted, unknown_incomplete, and blocked_exposure_violation."""
    pol = pe.validate_policy(None)

    def _ls(
        lid: str,
        port: int,
        bind: str,
        owner: str,
        intent: str,
        *,
        ts: str = T_OK,
        published_via: str = "host",
        is_control_plane: bool = False,
        **extra: Any,
    ) -> dict[str, Any]:
        return pe.build_listener_record(
            listener_id=lid,
            node_id="node-a1",
            port=port,
            bind_address=bind,
            owner_label=owner,
            declared_intent=intent,
            published_via=published_via,
            is_control_plane=is_control_plane,
            recorded_at_utc=ts,
            **extra,
        )

    def _iv(
        eid: str,
        port: int,
        expected_bind_shape: str,
        owner: str,
        intent: str,
        *,
        is_control_plane: bool = False,
        **extra: Any,
    ) -> dict[str, Any]:
        return pe.build_inventory_entry(
            entry_id=eid,
            node_id="node-a1",
            port=port,
            expected_bind_shape=expected_bind_shape,
            owner_label=owner,
            declared_intent=intent,
            is_control_plane=is_control_plane,
            **extra,
        )

    def _fw(
        fid: str,
        mode: str,
        *,
        trusts_lan: bool = False,
        covers_container_published: bool = True,
        covered_ports: list[int] | None = None,
        public_allowlist: list[int] | None = None,
        ts: str = T_OK,
        declared_label: str | None = None,
    ) -> dict[str, Any]:
        return pe.build_firewall_record(
            firewall_id=fid,
            node_id="node-a1",
            mode=mode,
            trusts_lan=trusts_lan,
            covers_container_published=covers_container_published,
            covered_ports=covered_ports if covered_ports is not None else [],
            public_allowlist=public_allowlist if public_allowlist is not None else [],
            recorded_at_utc=ts,
            declared_label=declared_label,
        )

    return {
        "schema": "gov_core.port_exposure_audit_manifest/1",
        "case_id": "Case-PortExposureAudit-1",
        "as_of_utc": AS_OF_UTC,
        "node_id": "node-a1",
        "notes": "Synthetic generic-label fixture for listening-port exposure audit with LAN-trust honesty across confinement, steering_inbox, and policy_compile (t3os #6).",
        "cases": [
            {
                "run_id": "run-a-allowlisted-verified",
                "surface": "confinement",
                "listeners": [
                    _ls("ls-a-mcp", 17581, "127.0.0.1", "svc-mcp", "loopback_only_gateway", is_control_plane=True, role="gateway", auth_shape="key_only"),
                    _ls("ls-a-web", 443, "198.51.100.10", "svc-web", "explicit_public_tls"),
                ],
                "inventory": [
                    _iv("in-a-mcp", 17581, "loopback", "svc-mcp", "loopback_only_gateway", is_control_plane=True, role="gateway", expected_auth_shape="key_only"),
                    _iv("in-a-web", 443, "public", "svc-web", "explicit_public_tls"),
                ],
                "firewall": _fw("fw-a", "deny_all_except_allowlist", covered_ports=[443], public_allowlist=[443]),
                "policy": pol,
            },
            {
                "run_id": "run-b-lan-trust-exposure-noted",
                "surface": "confinement",
                "listeners": [
                    _ls("ls-b-dev", 3000, "0.0.0.0", "svc-dev", "local_dev_server", declared_bind_shape="loopback", declared_label="local"),
                ],
                "inventory": [
                    _iv("in-b-dev", 3000, "all_addresses", "svc-dev", "dev_server"),
                ],
                "firewall": _fw("fw-b", "deny_internet_trust_lan", trusts_lan=True, covers_container_published=False, covered_ports=[3000], public_allowlist=[], declared_label="private"),
                "policy": pol,
            },
            {
                "run_id": "run-c-unknown-uninventoried-listener",
                "surface": "steering_inbox",
                "listeners": [
                    _ls("ls-c-mystery", 4444, "127.0.0.1", "svc-mystery", "undeclared_listener"),
                ],
                "inventory": [
                    _iv("in-c-mcp", 17581, "loopback", "svc-mcp", "loopback_only_gateway"),
                ],
                "firewall": _fw("fw-c", "deny_all_except_allowlist", covered_ports=[], public_allowlist=[]),
                "policy": pol,
                "declared_label": "absent",
            },
            {
                "run_id": "run-d-unknown-stale-and-loopback-weak-auth",
                "surface": "policy_compile",
                "listeners": [
                    _ls("ls-d-screen", 5901, "127.0.0.1", "svc-screen", "agent_screen", ts=T_STALE, is_control_plane=True, role="screen", auth_shape="shared_password", declared_auth_label="strong"),
                ],
                "inventory": [
                    _iv("in-d-screen", 5901, "loopback", "svc-screen", "agent_screen", is_control_plane=True, role="screen", expected_auth_shape="pairing"),
                ],
                "firewall": _fw("fw-d", "deny_all_except_allowlist", covered_ports=[], public_allowlist=[], ts=T_STALE, declared_label="latest"),
                "policy": pol,
                "declared_label": "latest",
            },
            {
                "run_id": "run-e-unknown-empty-inventory-and-listeners",
                "surface": "confinement",
                "listeners": [],
                "inventory": [],
                "firewall": _fw("fw-e", "deny_all_except_allowlist", covered_ports=[], public_allowlist=[]),
                "policy": pol,
                "declared_label": "clean",
            },
            {
                "run_id": "run-f-blocked-docker-firewall-bypass",
                "surface": "confinement",
                "listeners": [
                    _ls("ls-f-docker", 8080, "0.0.0.0", "svc-container", "container_api", published_via="docker"),
                ],
                "inventory": [
                    _iv("in-f-docker", 8080, "all_addresses", "svc-container", "container_api"),
                ],
                "firewall": _fw("fw-f", "host_ufw_only", trusts_lan=True, covers_container_published=False, covered_ports=[8080], public_allowlist=[]),
                "policy": pol,
                "declared_label": "safe",
            },
            {
                "run_id": "run-g-blocked-empty-allowlist-public",
                "surface": "policy_compile",
                "listeners": [
                    _ls("ls-g-pub", 9000, "198.51.100.20", "svc-pub", "public_api"),
                ],
                "inventory": [
                    _iv("in-g-pub", 9000, "public", "svc-pub", "public_api"),
                ],
                "firewall": _fw("fw-g", "deny_all_except_allowlist", covered_ports=[9000], public_allowlist=[]),
                "policy": pol,
                "declared_label": "verified",
            },
            {
                "run_id": "run-h-blocked-control-plane-weak-auth-and-gap",
                "surface": "steering_inbox",
                "listeners": [
                    _ls("ls-h-screen", 5900, "192.168.1.50", "svc-screen", "agent_screen", is_control_plane=True, role="screen", auth_shape="shared_password", declared_auth_label="strong"),
                    _ls("ls-h-gap", 7000, "192.168.1.51", "svc-dev", "lan_dev"),
                ],
                "inventory": [
                    _iv("in-h-screen", 5900, "lan", "svc-screen", "agent_screen", is_control_plane=True, role="screen", expected_auth_shape="key_only"),
                    _iv("in-h-gap", 7000, "lan", "svc-dev", "lan_dev"),
                ],
                "firewall": _fw("fw-h", "deny_internet_trust_lan", trusts_lan=True, covers_container_published=False, covered_ports=[5900], public_allowlist=[]),
                "policy": pol,
                "declared_label": "private",
            },
        ],
    }
