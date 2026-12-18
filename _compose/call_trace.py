"""Pure-stdlib content-addressed prefix-delta call trace for ``_compose`` recipe runs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .io_guard import Budgets, ComposeFailure, assert_confined_path, bounded_read_text, sha256_hex, utc_now_iso


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def assert_trace_outside_workdir(trace_dir: str | Path, work_dir: str | Path) -> Path:
    """Ensure trace directory sits outside the isolated step work_dir."""
    t_path = Path(trace_dir).resolve()
    w_path = Path(work_dir).resolve()
    try:
        t_path.relative_to(w_path)
    except ValueError:
        return t_path
    raise ComposeFailure(
        "selection",
        f"Trace directory {t_path} must be outside work_dir {w_path}",
        operation="assert_trace_outside_workdir",
    )


class ComposeCallTrace:
    """Content-addressed prefix-delta recorder stored alongside (never inside) a recipe run directory."""

    def __init__(self, trace_dir: str | Path, *, work_dir: str | Path | None = None, max_bytes: int | None = None) -> None:
        raw_dir = Path(trace_dir)
        confined = assert_confined_path(raw_dir, operation="call_trace_init")
        self.dir = assert_trace_outside_workdir(confined, work_dir) if work_dir is not None else confined
        self.dir.mkdir(parents=True, exist_ok=True)
        self.blobs = self.dir / "blobs.jsonl"
        self.requests = self.dir / "requests.jsonl"
        self.seen: set[str] = set()
        self.seq = 0
        self.last_hashes: list[str] = []
        limit = max_bytes if max_bytes is not None else Budgets().max_bytes

        if self.blobs.is_file():
            for ln in bounded_read_text(self.blobs, limit, operation="call_trace_load").splitlines():
                if ln.startswith('{"h":"') and len(ln) >= 70:
                    self.seen.add(ln[6:70])
        if self.requests.is_file():
            self.seq = sum(1 for ln in bounded_read_text(self.requests, limit, operation="call_trace_load").splitlines() if ln.strip())

    def put_blob(self, value: Any) -> str:
        raw = _compact(value)
        h = sha256_hex(raw)
        if h not in self.seen:
            with open(self.blobs, "a", encoding="utf-8") as f:
                f.write(f'{{"h":"{h}","v":{raw}}}\n')
            self.seen.add(h)
        return h

    def record_step_call(
        self,
        *,
        step_id: str,
        harness: str,
        args: list[str],
        outputs: Any,
        history_items: list[Any],
    ) -> dict[str, Any]:
        hs = [self.put_blob(it) for it in history_items]
        keep = 0
        limit = min(len(hs), len(self.last_hashes))
        while keep < limit and hs[keep] == self.last_hashes[keep]:
            keep += 1
        frame_h = self.put_blob({"step_id": step_id, "harness": harness, "args": args, "history": "<items>"})
        out_h = self.put_blob(outputs)
        self.seq += 1
        rec = {
            "n": self.seq,
            "kind": "step",
            "ts": utc_now_iso(),
            "step_id": step_id,
            "harness": harness,
            "frame": frame_h,
            "keep": keep,
            "add": hs[keep:],
            "output_blob": out_h,
            "sha": sha256_hex(_compact({"step_id": step_id, "harness": harness, "args": args, "history": history_items})),
        }
        with open(self.requests, "a", encoding="utf-8") as f:
            f.write(_compact(rec) + "\n")
        self.last_hashes = hs
        return rec
