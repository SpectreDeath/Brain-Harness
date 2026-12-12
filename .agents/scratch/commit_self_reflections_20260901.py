import os
import sys
import json
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')

harness_root = Path(r"d:\GitHub\projects\Brain Harness")
knowledge_root = harness_root / ".harness" / "knowledge"

kis = [
    {
        "id": "ki_self_20260901_01",
        "title": "Multi-Store Autobiographical Memory Federation",
        "source_target": "C:\\Users\\spectre\\.gemini\\antigravity-ide\\conversations",
        "detected_format": "antigravity_ide_autobiographical_store",
        "timestamp": "2026-09-01T17:35:00Z",
        "isnad": {
            "decision_id": "dec_20260901_self_01",
            "claims": [
                {
                    "assertion": "Antigravity IDE partitions session state into ACID SQLite WAL databases (.db) and streaming JSONL step logs (transcript.jsonl). Agents querying SQLite databases during active sessions must use explicit read-only URI mode (file:...?mode=ro) to eliminate lock contention with live IDE worker proactors while federating streaming JSONL parsers for multi-turn step transcripts.",
                    "lineage": [
                        {
                            "node_type": "primary_code",
                            "uri": "C:/Users/spectre/.gemini/antigravity-ide/conversations/e3aff7ce-7b79-49e4-93c5-030d20470a89.db",
                            "verified": True
                        },
                        {
                            "node_type": "primary_code",
                            "uri": "C:/Users/spectre/.gemini/antigravity-ide/brain/e3aff7ce-7b79-49e4-93c5-030d20470a89/.system_generated/logs/transcript.jsonl",
                            "verified": True
                        },
                        {
                            "node_type": "visual_brief",
                            "uri": "C:/Users/spectre/AppData/Local/Temp/harness-reflection-20260901-173500.html",
                            "verified": True
                        }
                    ]
                }
            ],
            "status": "VERIFIED"
        },
        "tags": [
            "memory_architecture",
            "autobiographical_reflection",
            "sqlite_proactor",
            "wal_isolation",
            "endogenous_memory",
            "self_reflection"
        ],
        "context": "Multi-Store Autobiographical Memory Federation & Read-Only SQLite WAL Access",
        "distilled_learning": """# KI: Multi-Store Autobiographical Memory Federation

## Operational Summary
Antigravity IDE maintains two distinct storage layers for session execution:
1. **Binary SQLite ACID Stores (`.db`)**: Holds structured tables (`trajectory_meta`, `steps`, `gen_metadata`, `executor_metadata`, `trajectory_metadata_blob`) managed with Write-Ahead Logging (WAL) and shared memory (`.db-shm`, `.db-wal`) by active worker proactors.
2. **Streaming JSONL Transcripts (`transcript.jsonl`)**: Holds append-only, human-readable line-delimited records in the brain trajectory directory.

When extracting endogenous memories or conducting introspective reflection loops across active IDE sessions, attempting direct write or exclusive locking connections against `.db` files can cause SQLite locking contention (`sqlite3.OperationalError: database is locked`). Agents must unconditionally connect using read-only URI mode (`sqlite3.connect('file:' + path + '?mode=ro', uri=True)`) and stream JSONL step lines for large historical trajectory audits.

## Invariant Rule
Always federate memory queries across read-only SQLite URIs and streaming JSONL parsers; never execute synchronous blocking writes or acquire write locks on active conversation databases during agent reflection."""
    },
    {
        "id": "ki_self_20260901_02",
        "title": "Windows UTF-8 Stream Codec Isolation",
        "source_target": "d:\\GitHub\\projects\\Brain Harness",
        "detected_format": "python_cross_platform_runtime",
        "timestamp": "2026-09-01T17:35:00Z",
        "isnad": {
            "decision_id": "dec_20260901_self_02",
            "claims": [
                {
                    "assertion": "Python processes spawned on Windows without explicit stream reconfiguration fall back to legacy console code pages (cp1252) and crash with UnicodeEncodeError when emitting Unicode DAG symbols (→, ➔, ✓, ∑). All CLI scripts, reflection extractors, and test runners must unconditionally configure sys.stdout to UTF-8 at process entrypoints.",
                    "lineage": [
                        {
                            "node_type": "primary_code",
                            "uri": "src/harness/commands/main.py#L1-L80",
                            "verified": True
                        },
                        {
                            "node_type": "primary_code",
                            "uri": ".agents/scratch/inspect_all_reflections.py#L1-L25",
                            "verified": True
                        },
                        {
                            "node_type": "visual_brief",
                            "uri": "C:/Users/spectre/AppData/Local/Temp/harness-reflection-20260901-173500.html",
                            "verified": True
                        }
                    ]
                }
            ],
            "status": "VERIFIED"
        },
        "tags": [
            "platform_isolation",
            "windows_proactor",
            "stream_codecs",
            "utf8_encoding",
            "endogenous_memory",
            "self_reflection"
        ],
        "context": "Windows UTF-8 Stream Codec Isolation for Unicode DAG & Math Symbols",
        "distilled_learning": """# KI: Windows UTF-8 Stream Codec Isolation

## Operational Summary
Across Windows host systems, Python's default standard output and error streams initialize with the system active code page (`cp1252` or `windows-1252`). When agent reflection scripts, CLI tree formatters, or test reporters emit Unicode arrows (`→`, `➔`), checkmarks (`✓`), or mathematical notation (`$\beta$`, `$\gamma$`, `$\sum$`), unconfigured stdout streams immediately raise:
`UnicodeEncodeError: 'charmap' codec can't encode character ... character maps to <undefined>`.

To ensure complete terminal idempotency across operating systems without stripping rich visual artifacts:
1. Reconfigure standard streams at module import: `sys.stdout.reconfigure(encoding='utf-8')` and `sys.stderr.reconfigure(encoding='utf-8')`.
2. Explicitly set environment variable `PYTHONIOENCODING=utf-8` in subprocess runners and background tasks.

## Invariant Rule
All CLI entrypoints, background task runners, and reflection extractors must explicitly enforce UTF-8 stream reconfiguration at module initialization to eliminate charmap encode crashes across Windows environments."""
    },
    {
        "id": "ki_self_20260901_03",
        "title": "Stateless MCP Scientific Bridge Isolation",
        "source_target": "d:\\GitHub\\projects\\Brain Harness\\src\\harness\\mcp",
        "detected_format": "mcp_server_protocol_2026_07_28",
        "timestamp": "2026-09-01T17:35:00Z",
        "isnad": {
            "decision_id": "dec_20260901_self_03",
            "claims": [
                {
                    "assertion": "Heavy scientific and simulation domain capabilities (e.g. SEIR ODE parameter estimation, federal CDC/NIH data querying, SWI-Prolog epistemic validation, Clojure MCTS branching) must be encapsulated behind stateless Model Context Protocol (MCP 2026-07-28) servers with JSONSchema validation to prevent state mutation leaks and bounded token bloat in core agent loops.",
                    "lineage": [
                        {
                            "node_type": "primary_code",
                            "uri": "src/harness/mcp/server.py#L1-L150",
                            "verified": True
                        },
                        {
                            "node_type": "primary_code",
                            "uri": "d:/GitHub/projects/Strategify/strategify/plugins/mcp_bridge.py#L1-L210",
                            "verified": True
                        },
                        {
                            "node_type": "visual_brief",
                            "uri": "C:/Users/spectre/AppData/Local/Temp/harness-reflection-20260901-173500.html",
                            "verified": True
                        }
                    ]
                }
            ],
            "status": "VERIFIED"
        },
        "tags": [
            "plugin_seams",
            "mcp_2026_07_28",
            "scientific_bridges",
            "json_schema",
            "stateless_tools",
            "endogenous_memory",
            "self_reflection"
        ],
        "context": "Stateless Model Context Protocol (MCP) Scientific Bridge & Simulation Isolation",
        "distilled_learning": """# KI: Stateless MCP Scientific Bridge Isolation

## Operational Summary
Coupling heavy scientific packages (SciPy ODE integrators, NetworkX flow algorithms, PySwip Prolog bindings, Leiningen Clojure MCTS subprocesses, CDC/NIH REST clients) directly into the agent kernel or ReAct step loops introduces fatal architectural friction:
- State mutation across sequential steps leads to unpredictable model observations.
- Heavy C-extensions or external interpreters can destabilize asynchronous Python runtimes.

Exposing these domain subsystems via stateless Model Context Protocol (MCP spec version 2026-07-28) servers provides:
1. **Stateless Tool Invocations**: Input payloads are strictly validated against typed JSONSchema contracts.
2. **Subprocess Sandboxing**: Heavy computational solvers execute in dedicated subprocesses, returning serializable observation payloads.
3. **Cross-Language Interoperability**: Language-agnostic bridges (Prolog, Clojure, TypeScript) integrate seamlessly into Python agent loops without shared memory hazards.

## Invariant Rule
All heavy scientific pipelines, foreign language interpreters, and external API gateways must be exposed via stateless MCP 2026-07-28 tool servers with strict JSONSchema validation rather than in-process stateful singleton bindings."""
    },
    {
        "id": "ki_self_20260901_04",
        "title": "Dynamic 5D Compute Complexity Budgeting",
        "source_target": "d:\\GitHub\\projects\\Brain Harness\\.agents\\skills\\compute-model-assessor",
        "detected_format": "compute_complexity_assessor",
        "timestamp": "2026-09-01T17:35:00Z",
        "isnad": {
            "decision_id": "dec_20260901_self_04",
            "claims": [
                {
                    "assertion": "Autonomous multi-agent swarms, wargames, and large codebase audits require dynamic compute complexity scoring across 5 orthogonal dimensions (Span, Depth, Concurrency, Rigor, Domain Heterogeneity); tasks scoring composite complexity >= 0.75 must automatically lock model reasoning budgets to High and extend async subprocess timeouts to 300s+.",
                    "lineage": [
                        {
                            "node_type": "primary_code",
                            "uri": ".agents/skills/compute-model-assessor/SKILL.md#L1-L150",
                            "verified": True
                        },
                        {
                            "node_type": "visual_brief",
                            "uri": "C:/Users/spectre/AppData/Local/Temp/compute-assessor-20260831-231500.html",
                            "verified": True
                        },
                        {
                            "node_type": "visual_brief",
                            "uri": "C:/Users/spectre/AppData/Local/Temp/harness-reflection-20260901-173500.html",
                            "verified": True
                        }
                    ]
                }
            ],
            "status": "VERIFIED"
        },
        "tags": [
            "compute_calibration",
            "5d_complexity",
            "model_routing",
            "reasoning_budget",
            "endogenous_memory",
            "self_reflection"
        ],
        "context": "Dynamic 5D Compute Complexity Assessment & Reasoning Budget Escalation",
        "distilled_learning": """# KI: Dynamic 5D Compute Complexity Budgeting

## Operational Summary
Complex software engineering, multi-agent game-theoretic swarms (Strategify), and large repository audits (OpenClaw, CellCog, SME) exhibit multi-dimensional structural entropy. Attempting to execute such workflows with standard low-reasoning configurations causes context thrashing, shallow heuristic guessing, and step timeout failures.

The 5-Dimensional Complexity Vector evaluates:
1. **Span (Breadth)**: Total source LOC, package count, and directory breadth.
2. **Depth (Abstraction)**: AST nesting levels, metaprogramming, and recursive graph traversal.
3. **Concurrency**: Asynchronous event streams, subprocess sandboxing, and parallel agent fan-outs.
4. **Rigor (Verification)**: Type coverage, formal SMT solvers, and test suites.
5. **Domain Heterogeneity**: Multi-language bridges (Python, TypeScript, Prolog, Clojure) and disparate scientific domains.

When composite complexity reaches $\ge 0.75$, the agent harness must automatically:
- Lock model selection to High reasoning tiers (Gemini 3.7 Flash High / Claude 3.7 Sonnet Extended Thinking / OpenAI o3-mini High).
- Extend asynchronous tool execution timeouts to 300s+ to prevent premature proactor cancellation.
- Budget deterministic pre-LLM context optimization (PageRanked Repo Maps and middle-out pruning).

## Invariant Rule
Workflows with composite 5D complexity $\ge 0.75$ must escalate the model reasoning tier to High and scale async subprocess timeouts proportionally before dispatching multi-agent execution steps."""
    }
]

for ki in kis:
    ki_dir = knowledge_root / ki["id"]
    ki_dir.mkdir(parents=True, exist_ok=True)
    
    meta_path = ki_dir / "metadata.json"
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(ki, f, indent=2)
        
    summary_path = ki_dir / "summary.md"
    summary_content = f"""# {ki['title']}

## Metadata
- **KI ID**: `{ki['id']}`
- **Source Target**: `{ki['source_target']}`
- **Format**: `{ki['detected_format']}`
- **Timestamp**: `{ki['timestamp']}`
- **Status**: `{ki['isnad']['status']}`

## Distilled Learning
{ki['distilled_learning']}

## Primary Lineage
"""
    for claim in ki['isnad']['claims']:
        summary_content += f"- **Assertion**: {claim['assertion']}\n"
        for line in claim['lineage']:
            summary_content += f"  - `{line['node_type']}`: `{line['uri']}` (Verified: {line['verified']})\n"
            
    summary_path.write_text(summary_content, encoding="utf-8")
    print(f"Committed Knowledge Item to Vault: {ki['id']}")

print("All 4 Self-Reflection KIs successfully committed to .harness/knowledge/!")
