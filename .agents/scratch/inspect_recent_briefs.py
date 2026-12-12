import os
import sys
import json
import glob
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')

temp_dir = Path(os.environ.get("TEMP", r"C:\Users\spectre\AppData\Local\Temp"))

recent_briefs = [
    "harness-reflection-20260831-192500.html",
    "repo-reader-20260831-231500.html",
    "data-topology-review-20260831-231500.html",
    "compute-assessor-20260831-231500.html",
    "repo-reader-20260831-185900.html",
    "data-topology-review-20260831-185900.html",
    "compute-assessor-20260831-185900.html",
    "compute-assessor-20260831-162000.html",
    "data-topology-review-20260831-162000.html",
    "repo-reader-20260831-162000.html"
]

print("=== INSPECTING RECENT VISUAL BRIEF EXCERPTS ===")
for b_name in recent_briefs:
    b_path = temp_dir / b_name
    if b_path.exists():
        content = b_path.read_text(encoding="utf-8", errors="ignore")
        print(f"\n--- BRIEF: {b_name} (Length: {len(content)}) ---")
        # Extract title and headings
        lines = content.splitlines()
        headings = [l.strip() for l in lines if l.strip().startswith("<h") or "title" in l.lower()][:8]
        print("  Headings/Tags:", headings)
        # Search for key sections
        for kw in ["Invariant", "Anti-Pattern", "Blast Radius", "Decision", "Mermaid", "Isnad", "Findings"]:
            matches = [l.strip() for l in lines if kw.lower() in l.lower()][:2]
            if matches:
                print(f"  [{kw}]: {matches[0][:120]}")
