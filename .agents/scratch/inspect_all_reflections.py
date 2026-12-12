import os
import sys
import json
import sqlite3
import glob
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')

harness_root = Path(r"d:\GitHub\projects\Brain Harness")
kroot = harness_root / ".harness" / "knowledge"
skills_root = harness_root / ".agents" / "skills"
brain_dir = Path(r"C:\Users\spectre\.gemini\antigravity-ide\brain")
conv_dir = Path(r"C:\Users\spectre\.gemini\antigravity-ide\conversations")
temp_dir = Path(os.environ.get("TEMP", r"C:\Users\spectre\AppData\Local\Temp"))

print("=== 1. INSPECTING SQLITE CONVERSATION DBS ===")
dbs = sorted(conv_dir.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
print(f"Total .db files found: {len(dbs)}")
for db_path in dbs[:5]:
    print(f"\nDB: {db_path.name} (size: {db_path.stat().st_size} bytes, mtime: {db_path.stat().st_mtime})")
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = [r[0] for r in cursor.fetchall()]
        print(f"  Tables: {tables}")
        for t in tables:
            cursor.execute(f"SELECT count(*) FROM {t}")
            cnt = cursor.fetchone()[0]
            print(f"    Table {t}: {cnt} rows")
            if cnt > 0 and t in ['messages', 'conversation', 'sessions', 'steps', 'events']:
                cursor.execute(f"SELECT * FROM {t} LIMIT 2")
                rows = cursor.fetchall()
                col_names = [d[0] for d in cursor.description]
                print(f"      Columns: {col_names}")
        conn.close()
    except Exception as e:
        print(f"  DB Error: {e}")

print("\n=== 2. ANALYZING RECENT BRAIN CONVERSATION TRANSCRIPTS & TRAJECTORIES ===")
brain_dirs = sorted([d for d in brain_dir.glob("*") if d.is_dir()], key=lambda p: p.stat().st_mtime, reverse=True)

trajectories = []
for b in brain_dirs[:20]:
    t_file = b / ".system_generated" / "logs" / "transcript.jsonl"
    plan_file = b / "implementation_plan.md"
    walk_file = b / "walkthrough.md"
    
    user_prompts = []
    tool_calls = []
    errors = []
    
    if t_file.exists():
        try:
            with open(t_file, "r", encoding="utf-8") as f:
                for line in f:
                    data = json.loads(line)
                    t_type = data.get("type")
                    if t_type == "USER_INPUT":
                        user_prompts.append(data.get("content", "")[:200])
                    elif data.get("tool_calls"):
                        for tc in data["tool_calls"]:
                            tool_calls.append(tc.get("tool_name", tc.get("name", "unknown")))
                    if data.get("status") == "ERROR" or "error" in str(data.get("content", "")).lower()[:100]:
                        errors.append(str(data.get("content", ""))[:150])
        except Exception as e:
            pass
            
    trajectories.append({
        "cid": b.name,
        "mtime": b.stat().st_mtime,
        "prompts_count": len(user_prompts),
        "first_prompt": user_prompts[0] if user_prompts else "N/A",
        "tool_calls_count": len(tool_calls),
        "has_plan": plan_file.exists(),
        "has_walkthrough": walk_file.exists(),
        "errors_count": len(errors)
    })

for tr in trajectories[:12]:
    print(f"- CID {tr['cid'][:8]}: Prompts={tr['prompts_count']}, Tools={tr['tool_calls_count']}, Plan={tr['has_plan']}, Walk={tr['has_walkthrough']}, Errors={tr['errors_count']}")
    print(f"  First Prompt: {tr['first_prompt'][:100]}...")

print("\n=== 3. HARVESTING VISUAL BRIEFS IN TEMP ===")
brief_patterns = ["*architecture-review*.html", "*compute-assessor*.html", "*brief*.html", "*harness*.html", "*data-topology*.html", "*repo-reader*.html", "*repo-to-plugin*.html"]
harvested_briefs = []
for p in brief_patterns:
    for bf in temp_dir.glob(p):
        harvested_briefs.append(bf)

# Remove duplicates
harvested_briefs = sorted(list(set(harvested_briefs)), key=lambda f: f.stat().st_mtime, reverse=True)
print(f"Total harvested visual briefs in TEMP: {len(harvested_briefs)}")
for hb in harvested_briefs[:15]:
    print(f"- {hb.name} (size: {hb.stat().st_size} bytes, mtime: {hb.stat().st_mtime})")

