import os
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')

scratch_dir = Path(r"C:\Users\spectre\.gemini\antigravity-ide\scratch")

print("=== 1. DIAGNOSE_CORPUS.PY ===")
print((scratch_dir / "diagnose_corpus.py").read_text(encoding="utf-8", errors="ignore"))

print("\n=== 2. TOOLS_FASTSTYLOMETRY.PY ===")
print((scratch_dir / "tools_faststylometry.py").read_text(encoding="utf-8", errors="ignore"))

print("\n=== 3. TEST_STYLOMETRY.PY ===")
print((scratch_dir / "test_stylometry.py").read_text(encoding="utf-8", errors="ignore"))

print("\n=== 4. TEST_DEBUG_OUTPUT.TXT (CLEANED) ===")
# Reading potentially UTF-16 LE file produced by powershell redirect
raw_bytes = (scratch_dir / "test_debug_output.txt").read_bytes()
try:
    print(raw_bytes.decode("utf-16"))
except Exception:
    print(raw_bytes.decode("utf-8", errors="ignore"))

print("\n=== 5. CI/CD JOB LOGS INSPECTION ===")
for jf in sorted(scratch_dir.glob("job_*.log"))[:3]:
    lines = jf.read_text(encoding="utf-8", errors="ignore").splitlines()
    error_lines = [l for l in lines if "error" in l.lower() or "fail" in l.lower() or "exception" in l.lower()]
    print(f"\n--- {jf.name} (Total lines: {len(lines)}, Error/Fail lines: {len(error_lines)}) ---")
    for el in error_lines[:8]:
        print("  ", el[:120])
