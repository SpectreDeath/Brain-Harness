"""Passive network protocol forensics & 7-layer fault isolation (zero active probing)."""

from __future__ import annotations

import ipaddress
import json
from pathlib import Path
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_json

_TCP_FLAG_BITS: tuple[tuple[int, str], ...] = (
    (0x01, "FIN"),
    (0x02, "SYN"),
    (0x04, "RST"),
    (0x08, "PSH"),
    (0x10, "ACK"),
    (0x20, "URG"),
    (0x40, "ECE"),
    (0x80, "CWR"),
)


def decode_tcp_flags(value: str | int) -> dict[str, Any]:
    """Decode hexadecimal or integer TCP control bits."""
    try:
        num = int(value, 16) if isinstance(value, str) and value.lower().startswith("0x") else int(value)
    except ValueError as exc:
        raise TargetFailure("malformed", f"Invalid TCP flags value: {value!r}", operation="decode_tcp_flags") from exc
    if not (0 <= num <= 0xFF):
        raise TargetFailure("malformed", f"TCP flags byte out of [0, 255]: {num}", operation="decode_tcp_flags")
    names = [name for bit, name in _TCP_FLAG_BITS if num & bit]
    anomalies: list[str] = []
    if (num & 0x29) == 0x29:
        anomalies.append("XMAS_SCAN_SIGNATURE")
    if num == 0:
        anomalies.append("NULL_SCAN_SIGNATURE")
    if (num & 0x03) == 0x03:
        anomalies.append("SYN_FIN_INVALID")
    return {"raw": num, "hex": f"0x{num:02x}", "flags": names, "anomalies": anomalies}


def describe_ipv4_subnet(cidr: str) -> dict[str, Any]:
    try:
        net = ipaddress.ip_network(cidr.strip(), strict=False)
    except ValueError as exc:
        raise TargetFailure("malformed", f"Invalid CIDR prefix {cidr!r}: {exc}", operation="describe_ipv4_subnet") from exc
    hosts = list(net.hosts()) if net.num_addresses <= 65_536 else []
    return {
        "cidr": str(net),
        "network_address": str(net.network_address),
        "broadcast_address": str(getattr(net, "broadcast_address", "")),
        "netmask": str(net.netmask),
        "num_addresses": net.num_addresses,
        "usable_hosts": max(0, net.num_addresses - 2) if net.version == 4 and net.prefixlen <= 30 else net.num_addresses,
        "is_private": net.is_private,
        "first_usable": str(hosts[0]) if hosts else None,
        "last_usable": str(hosts[-1]) if hosts else None,
    }


def diagnose_7layer_offline(
    snapshot: dict[str, Any],
    *,
    source_label: str = "<net_snapshot>",
) -> dict[str, Any]:
    """Run passive 7-layer fault isolation on an offline capture/telemetry snapshot."""
    if not isinstance(snapshot, dict):
        raise TargetFailure("malformed", "Network snapshot must be a JSON object", operation="diagnose_7layer_offline", path=source_label)

    dns_ok = snapshot.get("dns_resolved")
    route_ok = snapshot.get("route_reachable")
    tcp_ok = snapshot.get("tcp_handshake_ok")
    tls_ok = snapshot.get("tls_valid")
    app_status = snapshot.get("http_status")

    fault_layer = "none_detected"
    if route_ok is False:
        fault_layer = "L3_network_routing"
    elif dns_ok is False:
        fault_layer = "L7_dns_resolution"
    elif tcp_ok is False:
        fault_layer = "L4_tcp_transport"
    elif tls_ok is False:
        fault_layer = "L6_tls_presentation"
    elif isinstance(app_status, int) and app_status >= 400:
        fault_layer = "L7_application_policy"

    decoded_flags = [decode_tcp_flags(f) for f in (snapshot.get("tcp_flags") or [])]
    subnet_info = describe_ipv4_subnet(snapshot["subnet"]) if snapshot.get("subnet") else None

    facets = {
        "network_fault_audit": make_facet(
            "network_fault_audit",
            {
                "source_mode": "offline_capture",
                "fault_layer": fault_layer,
                "tri_state": {
                    "route_reachable": route_ok if route_ok is not None else "unknown",
                    "dns_resolved": dns_ok if dns_ok is not None else "unknown",
                    "tcp_handshake_ok": tcp_ok if tcp_ok is not None else "unknown",
                    "tls_valid": tls_ok if tls_ok is not None else "unknown",
                },
                "tcp_flags_decoded": decoded_flags,
                "subnet": subnet_info,
            },
            coverage=CoverageDeclaration.complete("network"),
            item_count=1,
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="network_fault_snapshot",
        facets=facets,
        signatures=[make_signature("net_7layer", fault_layer, {"subnet": snapshot.get("subnet")})],
        source_mode="offline_capture",
        sha256=sha256_hex(json.dumps(snapshot, sort_keys=True, default=str)),
    )


def diagnose_net_snapshot_file(path: str | Path, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    snap = bounded_read_json(path, b.max_bytes, operation="diagnose_net_snapshot_file")
    return diagnose_7layer_offline(snap, source_label=str(path))
