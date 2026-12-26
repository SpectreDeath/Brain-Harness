"""Synthetic generic-label fixture generator for offline HAR traffic contracts (stdlib only)."""

from __future__ import annotations

import json
from typing import Any


def make_traffic_contract_manifest() -> dict[str, Any]:
    """Generic fixture covering (a) clean+replay, (b) secret redaction across header/query/body, (c) conflicting shapes, (d) replay mismatch, (e) mutating single-obs."""
    return {
        "schema": "portal_core.traffic_contract_manifest/1",
        "case_id": "Case-TrafficContract-1",
        "as_of_utc": "2026-12-26T14:00:00Z",
        "notes": "Synthetic offline HAR fixture (generic Case-A/Subject-1 labels; no live capture, no live replay, no model call).",
        "cases": [
            {
                "case_id": "case-a-clean-replay-match",
                "source_label": "Case-A-Clean-1",
                "har": {
                    "log": {
                        "version": "1.2",
                        "entries": [
                            {
                                "startedDateTime": "2026-12-26T10:00:00Z",
                                "request": {
                                    "method": "GET",
                                    "url": "https://api.example.invalid/v1/items?page=1",
                                    "headers": [{"name": "accept", "value": "application/json"}],
                                },
                                "response": {
                                    "status": 200,
                                    "headers": [{"name": "content-type", "value": "application/json"}],
                                    "content": {
                                        "mimeType": "application/json",
                                        "text": json.dumps({"items": [{"id": 1, "label": "Subject-1"}]}),
                                    },
                                },
                            }
                        ],
                    }
                },
            },
            {
                "case_id": "case-b-secret-redaction-held",
                "source_label": "Case-A-Secrets-1",
                "declared_labels": ["sanitized", "public"],
                "har": {
                    "log": {
                        "version": "1.2",
                        "entries": [
                            {
                                "startedDateTime": "2026-12-26T10:05:00Z",
                                "request": {
                                    "method": "POST",
                                    "url": "https://api.example.invalid/v1/submit?api_key=placeholder_qkey_11",
                                    "headers": [
                                        {"name": "Cookie", "value": "sid=placeholder_cookie_22"},
                                        {"name": "Authorization", "value": "Basic cGxhY2Vob2xkZXI="},
                                    ],
                                    "postData": {
                                        "mimeType": "application/json",
                                        "text": json.dumps({"subject": "Subject-1", "access_token": "placeholder_btok_33"}),
                                    },
                                },
                                "response": {
                                    "status": 201,
                                    "headers": [{"name": "set-cookie", "value": "sid=placeholder_sc_44"}],
                                    "content": {"mimeType": "application/json", "text": json.dumps({"created": True})},
                                },
                            }
                        ],
                    }
                },
            },
            {
                "case_id": "case-c-conflicting-response-shapes",
                "source_label": "Case-A-Conflict-1",
                "har": {
                    "log": {
                        "version": "1.2",
                        "entries": [
                            {
                                "startedDateTime": "2026-12-26T10:10:00Z",
                                "request": {"method": "GET", "url": "https://api.example.invalid/v1/status", "headers": []},
                                "response": {
                                    "status": 200,
                                    "headers": [],
                                    "content": {"mimeType": "application/json", "text": json.dumps({"state": "ok"})},
                                },
                            },
                            {
                                "startedDateTime": "2026-12-26T10:11:00Z",
                                "request": {"method": "GET", "url": "https://api.example.invalid/v1/status", "headers": []},
                                "response": {
                                    "status": 200,
                                    "headers": [],
                                    "content": {"mimeType": "application/json", "text": json.dumps({"state": 1, "code": "alt"})},
                                },
                            },
                        ],
                    }
                },
            },
            {
                "case_id": "case-d-replay-mismatch-stays-candidate",
                "source_label": "Case-A-Mismatch-1",
                "simulate_replay_mismatch": True,
                "har": {
                    "log": {
                        "version": "1.2",
                        "entries": [
                            {
                                "startedDateTime": "2026-12-26T10:15:00Z",
                                "request": {"method": "GET", "url": "https://api.example.invalid/v1/record", "headers": []},
                                "response": {
                                    "status": 200,
                                    "headers": [],
                                    "content": {"mimeType": "application/json", "text": json.dumps({"id": 7})},
                                },
                            }
                        ],
                    }
                },
            },
            {
                "case_id": "case-e-mutating-single-obs",
                "source_label": "Case-A-Mutating-1",
                "declared_labels": ["read_only"],
                "har": {
                    "log": {
                        "version": "1.2",
                        "entries": [
                            {
                                "startedDateTime": "2026-12-26T10:20:00Z",
                                "request": {
                                    "method": "POST",
                                    "url": "https://api.example.invalid/v1/getSummary",
                                    "headers": [],
                                    "postData": {"mimeType": "application/json", "text": json.dumps({"id": "Subject-1"})},
                                },
                                "response": {
                                    "status": 200,
                                    "headers": [],
                                    "content": {"mimeType": "application/json", "text": json.dumps({"summary": "case-a"})},
                                },
                            }
                        ],
                    }
                },
            },
        ],
    }
