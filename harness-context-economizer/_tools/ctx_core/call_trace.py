"""Content-addressed prefix-delta call trace kept outside workspace/session reach."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .envelope import utc_now_iso
from .io_guard import TargetFailure


def _compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def assert_trace_outside_workspace(trace_dir: str | Path, workspace_dir: str | Path) -> Path:
    """Reject trace directories nested inside an agent-readable workspace or session folder."""
    t_path = Path(trace_dir).resolve()
    w_path = Path(workspace_dir).resolve()
    try:
        t_path.relative_to(w_path)
    except ValueError:
        return t_path
    raise TargetFailure(
        "selection",
        f"Trace directory {t_path} must sit outside workspace/session directory {w_path} so pruned context stays unreachable",
        operation="assert_trace_outside_workspace",
    )


def mark_cache_points(items: list[Any], points: list[int] | None) -> list[Any]:
    """Attach ephemeral cache_control markers at replay time without mutating stored blobs."""
    if not points:
        return list(items)
    out = list(items)
    for idx in points:
        entry = dict(out[idx])
        content = entry.get("content")
        if isinstance(content, list) and content:
            c_list = list(content)
            last_blk = dict(c_list[-1]) if isinstance(c_list[-1], dict) else {"type": "text", "text": str(c_list[-1])}
            last_blk["cache_control"] = {"type": "ephemeral"}
            c_list[-1] = last_blk
            entry["content"] = c_list
        out[idx] = entry
    return out


class ContentAddressedTrace:
    """Append-only prefix-delta request trace backed by blobs.jsonl + requests.jsonl."""

    def __init__(self, directory: str | Path, *, workspace_dir: str | Path | None = None) -> None:
        if workspace_dir is not None:
            self.dir = assert_trace_outside_workspace(directory, workspace_dir)
        else:
            self.dir = Path(directory).resolve()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.blobs_path = self.dir / "blobs.jsonl"
        self.requests_path = self.dir / "requests.jsonl"
        self.seen: set[str] = set()
        self.seq = 0
        self.last_hashes: list[str] = []

        if self.blobs_path.is_file():
            for line in self.blobs_path.read_text(encoding="utf-8").splitlines():
                if line.startswith('{"h":"') and len(line) >= 70:
                    self.seen.add(line[6:70])

        if self.requests_path.is_file():
            for line in self.requests_path.read_text(encoding="utf-8").splitlines():
                clean = line.strip()
                if not clean:
                    continue
                rec = json.loads(clean)
                if rec.get("kind") == "request":
                    self.seq = int(rec["n"])
                    self.last_hashes = self.last_hashes[: int(rec["keep"])] + list(rec.get("add") or [])

    def put_blob(self, value: Any) -> str:
        """Persist value once in blobs.jsonl and return its SHA-256 hash."""
        text = _compact_json(value)
        h = _sha256_text(text)
        if h not in self.seen:
            with open(self.blobs_path, "a", encoding="utf-8") as f:
                f.write(f'{{"h":"{h}","v":{text}}}\n')
            self.seen.add(h)
        return h

    def record_request(
        self,
        body: dict[str, Any],
        *,
        items_key: str = "input",
        turn: int = 1,
        cache_points: list[int] | None = None,
    ) -> dict[str, Any]:
        """Log a request as a prefix-delta against the previous item list + frame blob."""
        raw_items = list(body.get(items_key) or [])
        item_hashes = [self.put_blob(it) for it in raw_items]
        keep = 0
        limit = min(len(item_hashes), len(self.last_hashes))
        while keep < limit and item_hashes[keep] == self.last_hashes[keep]:
            keep += 1
        added = item_hashes[keep:]

        sent_body = {**body, items_key: mark_cache_points(raw_items, cache_points)} if cache_points else body
        sent_text = _compact_json(sent_body)
        sent_sha = _sha256_text(sent_text)

        frame_obj = {**body, items_key: "<items>"}
        frame_hash = self.put_blob(frame_obj)

        self.seq += 1
        rec: dict[str, Any] = {
            "n": self.seq,
            "kind": "request",
            "ts": utc_now_iso(),
            "turn": turn,
            "frame": frame_hash,
            "key": items_key,
            "keep": keep,
            "add": added,
            "items": len(item_hashes),
            "sha": sent_sha,
            "bytes": len(sent_text.encode("utf-8")),
        }
        if cache_points:
            rec["cache_points"] = list(cache_points)
        with open(self.requests_path, "a", encoding="utf-8") as f:
            f.write(_compact_json(rec) + "\n")
        self.last_hashes = item_hashes
        return rec

    def record_response(
        self,
        seq_num: int,
        *,
        ok: bool = True,
        output: list[Any] | None = None,
        status: int | None = None,
        error: str | None = None,
        usage: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        rec: dict[str, Any] = {"n": seq_num, "kind": "response", "ts": utc_now_iso(), "ok": ok}
        if output is not None:
            rec["output"] = [self.put_blob(o) for o in output]
        if status is not None:
            rec["status"] = status
        if error is not None:
            rec["error"] = error
        if usage is not None:
            rec["usage"] = usage
        with open(self.requests_path, "a", encoding="utf-8") as f:
            f.write(_compact_json(rec) + "\n")
        return rec

    def record_context_edit(
        self,
        *,
        turn: int,
        when: str,
        old_items: list[Any],
        new_items: list[Any],
    ) -> dict[str, Any]:
        old_hashes = [self.put_blob(it) for it in old_items]
        new_hashes = [self.put_blob(it) for it in new_items]
        old_set = set(old_hashes)
        new_set = set(new_hashes)
        rec = {
            "kind": "edit",
            "ts": utc_now_iso(),
            "turn": turn,
            "when": when,
            "removed": [h for h in old_hashes if h not in new_set],
            "added": [h for h in new_hashes if h not in old_set],
            "after": new_hashes,
        }
        with open(self.requests_path, "a", encoding="utf-8") as f:
            f.write(_compact_json(rec) + "\n")
        return rec


def reconstruct_request(trace_dir: str | Path, seq_num: int) -> dict[str, Any]:
    """Rebuild recorded request *seq_num* from prefix deltas and verify exact byte SHA-256."""
    t_dir = Path(trace_dir).resolve()
    blobs_path = t_dir / "blobs.jsonl"
    reqs_path = t_dir / "requests.jsonl"
    if not blobs_path.is_file() or not reqs_path.is_file():
        raise TargetFailure("not_found", f"Missing trace files under {t_dir}", operation="reconstruct_request")

    blobs: dict[str, Any] = {}
    for line in blobs_path.read_text(encoding="utf-8").splitlines():
        clean = line.strip()
        if clean:
            entry = json.loads(clean)
            blobs[entry["h"]] = entry["v"]

    item_hashes: list[str] = []
    target_rec: dict[str, Any] | None = None
    for line in reqs_path.read_text(encoding="utf-8").splitlines():
        clean = line.strip()
        if not clean:
            continue
        rec = json.loads(clean)
        if rec.get("kind") != "request":
            continue
        item_hashes = item_hashes[: int(rec["keep"])] + list(rec.get("add") or [])
        if int(rec["n"]) == int(seq_num):
            target_rec = rec
            break

    if target_rec is None:
        raise TargetFailure("not_found", f"Request n={seq_num} not found in {reqs_path}", operation="reconstruct_request")

    frame = dict(blobs[target_rec["frame"]])
    items = [blobs[h] for h in item_hashes]
    key = str(target_rec["key"])
    frame[key] = mark_cache_points(items, target_rec.get("cache_points"))
    rebuilt_sha = _sha256_text(_compact_json(frame))
    return {
        "n": seq_num,
        "sha_expected": target_rec["sha"],
        "sha_actual": rebuilt_sha,
        "verified": rebuilt_sha == target_rec["sha"],
        "item_count": len(items),
        "request": frame,
    }
