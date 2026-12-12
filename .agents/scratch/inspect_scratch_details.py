import os
import sys
import glob
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')

ide_scratch = Path(r"C:\Users\spectre\.gemini\antigravity-ide\scratch")
brain_dir = Path(r"C:\Users\spectre\.gemini\antigravity-ide\brain")

print("=== 1. SCRATCH SCRIPTS & CODE CONTENT ===")
py_files = sorted(ide_scratch.glob("*.py"))
for pf in py_files:
    print(f"\n--- {pf.name} (size: {pf.stat().st_size} bytes) ---")
    content = pf.read_text(encoding="utf-8", errors="ignore")
    print(content[:600])

print("\n=== 2. SCRATCH LOGS & JOB RUNNERS ===")
log_files = sorted(ide_scratch.glob("*.log"))
print(f"Total job log files: {len(log_files)}")
for lf in log_files[:4]:
    print(f"\n--- LOG: {lf.name} (size: {lf.stat().st_size} bytes) ---")
    lines = lf.read_text(encoding="utf-8", errors="ignore").splitlines()
    print("  Header lines:", lines[:5])
    print("  Footer lines:", lines[-5:] if len(lines) >= 5 else lines)

print("\n=== 3. DEBUG & OUTPUT TRACES ===")
txt_files = sorted(ide_scratch.glob("*.txt"))
for tf in txt_files:
    print(f"\n--- {tf.name} (size: {tf.stat().st_size} bytes) ---")
    content = tf.read_text(encoding="utf-8", errors="ignore")
    print(content[:300])

print("\n=== 4. BRAIN SCRATCH DIRECTORIES ===")
brain_scratch_dirs = sorted(brain_dir.glob("*/scratch"))
print(f"Found {len(brain_scratch_dirs)} brain trajectory scratch directories.")
for bsd in brain_scratch_dirs[:10]:
    items = list(bsd.glob("*"))
    if items:
        print(f"  {bsd.parent.name[:8]}.../scratch contains: {[it.name for it in items]}")
