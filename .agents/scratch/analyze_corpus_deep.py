import os
import sys
import json
import sqlite3
from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8')

conv_dir = Path(r"C:\Users\spectre\.gemini\antigravity-ide\conversations")
brain_dir = Path(r"C:\Users\spectre\.gemini\antigravity-ide\brain")
temp_dir = Path(os.environ.get("TEMP", r"C:\Users\spectre\AppData\Local\Temp"))

print("=== 1. AGGREGATE ANALYSIS OF CONVERSATIONS (.DB) ===")
db_files = sorted(conv_dir.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
print(f"Found {len(db_files)} SQLite conversation databases.")

total_steps = 0
step_types = Counter()
step_statuses = Counter()
tool_calls_counter = Counter()
error_samples = []

for db_path in db_files:
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        cur = conn.cursor()
        
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='steps'")
        if cur.fetchone():
            cur.execute("SELECT step_type, status, error_details, step_payload FROM steps")
            rows = cur.fetchall()
            total_steps += len(rows)
            for st, stat, err, payload in rows:
                step_types[st] += 1
                step_statuses[stat] += 1
                if err and err.strip():
                    error_samples.append((db_path.stem, st, str(err)[:200]))
                if payload:
                    try:
                        p_obj = json.loads(payload) if isinstance(payload, str) else payload
                        # check tool calls
                        if isinstance(p_obj, dict):
                            calls = p_obj.get("tool_calls", [])
                            for c in calls:
                                if isinstance(c, dict):
                                    tool_calls_counter[c.get("name", c.get("tool_name", "unknown"))] += 1
                    except Exception:
                        pass
        conn.close()
    except Exception as e:
        pass

print(f"Total steps indexed across all .db files: {total_steps}")
print(f"Step types distribution: {dict(step_types.most_common(10))}")
print(f"Step status distribution: {dict(step_statuses.most_common(10))}")
print(f"Top 15 Tool Calls: {dict(tool_calls_counter.most_common(15))}")
print(f"Total error events recorded in steps: {len(error_samples)}")

print("\n=== 2. AGGREGATE ANALYSIS OF BRAIN TRANSCRIPTS & ARTIFACTS ===")
brain_dirs = sorted([d for d in brain_dir.glob("*") if d.is_dir()], key=lambda p: p.stat().st_mtime, reverse=True)
print(f"Found {len(brain_dirs)} brain conversation directories.")

transcript_count = 0
total_transcript_lines = 0
transcript_types = Counter()
transcript_tools = Counter()
user_intent_topics = Counter()
common_failure_modes = Counter()

for b in brain_dirs:
    t_file = b / ".system_generated" / "logs" / "transcript.jsonl"
    if t_file.exists():
        transcript_count += 1
        try:
            with open(t_file, "r", encoding="utf-8") as f:
                for line in f:
                    total_transcript_lines += 1
                    data = json.loads(line)
                    t_type = data.get("type", "unknown")
                    transcript_types[t_type] += 1
                    
                    if t_type == "USER_INPUT":
                        content = data.get("content", "").lower()
                        if "slash_command" in content or "/" in content:
                            for token in content.split():
                                if token.startswith("/"):
                                    user_intent_topics[token.split("\n")[0][:30]] += 1
                        elif "audit" in content:
                            user_intent_topics["audit"] += 1
                        elif "plugin" in content or "forge" in content:
                            user_intent_topics["plugin_forge"] += 1
                        elif "refactor" in content or "deepen" in content:
                            user_intent_topics["deepen_architecture"] += 1
                        elif "reflect" in content or "harness-reflector" in content:
                            user_intent_topics["harness_reflector"] += 1
                        elif "fix" in content or "bug" in content:
                            user_intent_topics["bug_fix"] += 1
                            
                    if data.get("status") == "ERROR" or "error" in str(data.get("content", "")).lower()[:60]:
                        msg = str(data.get("content", "")).lower()
                        if "syntax" in msg or "syntaxerror" in msg:
                            common_failure_modes["syntax_or_bracket_error"] += 1
                        elif "timeout" in msg or "timed out" in msg:
                            common_failure_modes["execution_timeout"] += 1
                        elif "permission" in msg or "access" in msg:
                            common_failure_modes["permission_denied"] += 1
                        elif "filenotfound" in msg or "cannot find" in msg or "not found" in msg:
                            common_failure_modes["file_or_cmd_not_found"] += 1
                        elif "lock" in msg or "busy" in msg:
                            common_failure_modes["sqlite_or_resource_lock"] += 1
                        elif "charmap" in msg or "unicode" in msg or "codec" in msg:
                            common_failure_modes["windows_console_encoding"] += 1
                        else:
                            common_failure_modes["other_runtime_error"] += 1
        except Exception:
            pass

print(f"Total transcripts read: {transcript_count} ({total_transcript_lines} JSONL lines)")
print(f"Transcript step types: {dict(transcript_types.most_common(10))}")
print(f"User intent & trigger frequencies: {dict(user_intent_topics.most_common(15))}")
print(f"Empirical Failure & Friction Modes: {dict(common_failure_modes.most_common(10))}")

