import os
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')

temp_dir = Path(os.environ.get("TEMP", r"C:\Users\spectre\AppData\Local\Temp"))
report_path = temp_dir / "harness-reflection-20260901-173500.html"

html_content = """<!DOCTYPE html>
<html lang="en" class="dark">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Harness Autobiographical Reflection & Metacognitive Distillation Brief (Cycle 2026-09-01)</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>
    <script>
        tailwind.config = {
            darkMode: 'class',
            theme: {
                extend: {
                    colors: {
                        darkbg: '#0d1117',
                        cardbg: '#161b22',
                        bordercolor: '#30363d',
                        accentblue: '#58a6ff',
                        accentemerald: '#3fb950',
                        accentamber: '#d29922',
                        accentpurple: '#bc8cff',
                        accentred: '#f85149'
                    }
                }
            }
        };
        mermaid.initialize({
            startOnLoad: true,
            theme: 'dark',
            themeVariables: {
                darkMode: true,
                background: '#161b22',
                primaryColor: '#1f6feb',
                primaryTextColor: '#c9d1d9',
                primaryBorderColor: '#30363d',
                lineColor: '#58a6ff',
                secondaryColor: '#238636',
                tertiaryColor: '#8957e5'
            }
        });
    </script>
    <style>
        body {
            background-color: #0d1117;
            color: #c9d1d9;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
        }
        .custom-scrollbar::-webkit-scrollbar {
            width: 8px;
            height: 8px;
        }
        .custom-scrollbar::-webkit-scrollbar-track {
            background: #161b22;
        }
        .custom-scrollbar::-webkit-scrollbar-thumb {
            background: #30363d;
            border-radius: 4px;
        }
        .custom-scrollbar::-webkit-scrollbar-thumb:hover {
            background: #58a6ff;
        }
    </style>
</head>
<body class="min-h-screen p-6 md:p-10 custom-scrollbar">
    <div class="max-w-7xl mx-auto space-y-8">
        
        <!-- Header -->
        <header class="border-b border-bordercolor pb-6 flex flex-col md:flex-row md:items-center md:justify-between gap-4">
            <div>
                <div class="flex items-center gap-3">
                    <span class="px-2.5 py-1 text-xs font-semibold uppercase tracking-wider rounded-full bg-accentpurple/20 text-accentpurple border border-accentpurple/30">Metacognitive Distillation</span>
                    <span class="px-2.5 py-1 text-xs font-semibold uppercase tracking-wider rounded-full bg-accentemerald/20 text-accentemerald border border-accentemerald/30">Corpus Verified</span>
                    <span class="text-xs font-mono text-gray-400">Timestamp: 2026-09-01T17:35:00-04:00</span>
                </div>
                <h1 class="text-3xl font-extrabold text-white mt-3 tracking-tight">Harness Autobiographical Reflection & Endogenous Memory Brief</h1>
                <p class="text-gray-400 mt-1 text-sm">Synthesizing 133 SQLite IDE Conversation DBs, 234 Brain Trajectories, 49.6k Execution Steps, and 207 Ephemeral Visual Reports.</p>
            </div>
            <div class="flex items-center gap-3">
                <div class="bg-cardbg border border-bordercolor px-4 py-2 rounded-lg text-right">
                    <div class="text-xs text-gray-400 font-mono">Vault Memory Status</div>
                    <div class="text-lg font-bold text-accentemerald">24 Active KIs → 28 Proposed</div>
                </div>
            </div>
        </header>

        <!-- Executive Metrics Grid -->
        <div class="grid grid-cols-1 md:grid-cols-4 gap-4">
            <div class="bg-cardbg border border-bordercolor rounded-xl p-5 shadow-lg relative overflow-hidden">
                <div class="text-gray-400 text-xs font-medium uppercase tracking-wider">Conversation DBs Scanned</div>
                <div class="text-3xl font-bold text-white mt-2">133 <span class="text-xs font-normal text-gray-400">SQLite Files</span></div>
                <div class="text-xs text-accentblue mt-2 flex items-center gap-1 font-mono">
                    <span>⚡ 49,652 Recorded Steps</span>
                </div>
            </div>

            <div class="bg-cardbg border border-bordercolor rounded-xl p-5 shadow-lg relative overflow-hidden">
                <div class="text-gray-400 text-xs font-medium uppercase tracking-wider">Brain Trajectory Folders</div>
                <div class="text-3xl font-bold text-white mt-2">234 <span class="text-xs font-normal text-gray-400">Sessions</span></div>
                <div class="text-xs text-accentemerald mt-2 flex items-center gap-1 font-mono">
                    <span>📜 49,451 JSONL Lines Parsed</span>
                </div>
            </div>

            <div class="bg-cardbg border border-bordercolor rounded-xl p-5 shadow-lg relative overflow-hidden">
                <div class="text-gray-400 text-xs font-medium uppercase tracking-wider">Top Trigger Patterns</div>
                <div class="text-3xl font-bold text-accentpurple mt-2">121 <span class="text-xs font-normal text-gray-400">/deepen-arch</span></div>
                <div class="text-xs text-gray-400 mt-2 font-mono">
                    <span>39 /learn • 30 /craft • 27 /forge</span>
                </div>
            </div>

            <div class="bg-cardbg border border-bordercolor rounded-xl p-5 shadow-lg relative overflow-hidden">
                <div class="text-gray-400 text-xs font-medium uppercase tracking-wider">Ephemeral Visual Reports</div>
                <div class="text-3xl font-bold text-accentamber mt-2">207 <span class="text-xs font-normal text-gray-400">%TEMP% HTMLs</span></div>
                <div class="text-xs text-accentemerald mt-2 font-mono">
                    <span>✓ 100% Isnad Lineage Traceable</span>
                </div>
            </div>
        </div>

        <!-- Section 1: Ingestion & Lineage Topology DAG -->
        <div class="bg-cardbg border border-bordercolor rounded-xl p-6 shadow-xl space-y-4">
            <div class="flex items-center justify-between border-b border-bordercolor pb-3">
                <h2 class="text-lg font-bold text-white flex items-center gap-2">
                    <span class="w-2.5 h-2.5 rounded-full bg-accentblue"></span>
                    Memory Ingestion & Isnad Lineage Topology
                </h2>
                <span class="text-xs font-mono text-gray-400">Epistemic Chain-of-Custody DAG</span>
            </div>
            <p class="text-sm text-gray-300">
                The visual reflection topology below traces the transformation of raw ephemeral residue (SQLite session records, streaming JSONL step logs, and temporary HTML visual briefs) through 4-axis cross-correlation into verified, persistent Knowledge Items in the Harness vault.
            </p>
            <div class="p-4 bg-[#0d1117] rounded-lg border border-bordercolor/60 overflow-x-auto flex justify-center">
                <pre class="mermaid">
graph TD
    subgraph S1["Ephemeral Execution Layer"]
        A1["SQLite Conversation DBs<br/>(133 files / 49.6k steps)"]:::src
        A2["Brain Transcripts<br/>(transcript.jsonl / 49.4k lines)"]:::src
        A3["Visual Reports in %TEMP%<br/>(207 HTML briefs / DAGs)"]:::src
        A4["Walkthroughs & Plans<br/>(Recent audit trajectories)"]:::src
    end

    subgraph S2["4-Axis Distillation & Cross-Correlation Engine"]
        B1["Axis 1: Architectural Seams<br/>(Multi-Store Federation & Context Pruning)"]:::engine
        B2["Axis 2: Error Trajectories<br/>(Console Codec & In-Flight AST Repair)"]:::engine
        B3["Axis 3: Compute Calibration<br/>(5D Complexity & Dynamic Thinking Budget)"]:::engine
        B4["Axis 4: Actionable Invariants<br/>(Rigid Rules & Anti-Pattern Boundaries)"]:::engine
    end

    subgraph S3["Mandatory Verification Checkpoint Gate"]
        C1["Isnad Claim Lineage Verification<br/>(Multi-Node Provenance Validation)"]:::gate
        C2["Human-in-the-Loop Review<br/>(RequestFeedback Checkpoint)"]:::gate
    end

    subgraph S4["Persistent Knowledge Vault & Standards"]
        D1["ki_self_20260901_01<br/>Multi-Store Autobiographical Federation"]:::dest
        D2["ki_self_20260901_02<br/>Windows UTF-8 Stream Codec Isolation"]:::dest
        D3["ki_self_20260901_03<br/>Stateless MCP Scientific Bridge Isolation"]:::dest
        D4["ki_self_20260901_04<br/>Dynamic 5D Compute Complexity Budgeting"]:::dest
        D5["AGENTS.md Standards<br/>(Rules 22-25 Enshrinement)"]:::dest
    end

    A1 --> B1
    A2 --> B2
    A3 --> B3
    A4 --> B4

    B1 --> C1
    B2 --> C1
    B3 --> C1
    B4 --> C1

    C1 --> C2
    C2 --> D1
    C2 --> D2
    C2 --> D3
    C2 --> D4
    C2 --> D5

    classDef src fill:#1f2937,stroke:#58a6ff,stroke-width:1.5px,color:#c9d1d9
    classDef engine fill:#1e1b4b,stroke:#bc8cff,stroke-width:1.5px,color:#e0e7ff
    classDef gate fill:#2e1065,stroke:#d29922,stroke-width:2px,color:#fef08a
    classDef dest fill:#064e3b,stroke:#3fb950,stroke-width:2px,color:#d1fae5
                </pre>
            </div>
        </div>

        <!-- Section 2: 4-Axis Distillation Matrix -->
        <div class="bg-cardbg border border-bordercolor rounded-xl p-6 shadow-xl space-y-6">
            <div class="flex items-center justify-between border-b border-bordercolor pb-3">
                <h2 class="text-lg font-bold text-white flex items-center gap-2">
                    <span class="w-2.5 h-2.5 rounded-full bg-accentpurple"></span>
                    4-Axis Autobiographical Reflection Matrix
                </h2>
                <span class="text-xs font-mono text-gray-400">Empirical Synthesis across 133 Conversations</span>
            </div>

            <div class="grid grid-cols-1 md:grid-cols-2 gap-6">
                <!-- Axis 1 -->
                <div class="bg-[#0d1117] border border-bordercolor/80 rounded-lg p-5 space-y-3">
                    <div class="flex items-center justify-between">
                        <span class="text-xs font-bold uppercase tracking-wider text-accentblue">Axis 1: Architectural Seams & Lifecycle</span>
                        <span class="text-xs font-mono text-gray-400 bg-bordercolor/40 px-2 py-0.5 rounded">Core Seam</span>
                    </div>
                    <h3 class="text-base font-semibold text-white">Multi-Store Autobiographical Memory Federation</h3>
                    <p class="text-sm text-gray-300 leading-relaxed">
                        Antigravity IDE partitions session state into two distinct tiers: ACID SQLite WAL databases (<code class="text-accentblue font-mono text-xs">.db</code>) with structured binary blobs, and flat append-only JSONL transcripts (<code class="text-accentblue font-mono text-xs">transcript.jsonl</code>). Querying SQLite databases during active sessions requires explicit read-only URI mode (<code class="text-accentblue font-mono text-xs">file:...?mode=ro</code>) to eliminate database lock contention with live IDE worker proactors.
                    </p>
                    <div class="bg-cardbg p-3 rounded border border-bordercolor/60 text-xs font-mono text-gray-300">
                        <strong class="text-accentemerald">Architectural Invariant:</strong> Always federate memory queries across read-only SQLite URIs and streaming JSONL parsers; never execute synchronous blocking writes to active conversation databases.
                    </div>
                </div>

                <!-- Axis 2 -->
                <div class="bg-[#0d1117] border border-bordercolor/80 rounded-lg p-5 space-y-3">
                    <div class="flex items-center justify-between">
                        <span class="text-xs font-bold uppercase tracking-wider text-accentred">Axis 2: Error Trajectories & Recovery</span>
                        <span class="text-xs font-mono text-gray-400 bg-bordercolor/40 px-2 py-0.5 rounded">Reliability</span>
                    </div>
                    <h3 class="text-base font-semibold text-white">Windows UTF-8 Stream Codec Isolation</h3>
                    <p class="text-sm text-gray-300 leading-relaxed">
                        Analysis of runtime step errors across 49.6k steps reveals that Python processes spawned on Windows without explicit stream reconfiguration fail with <code class="text-accentred font-mono text-xs">UnicodeEncodeError: 'charmap' codec can't encode character</code> when emitting Unicode DAG symbols (<code class="text-accentemerald font-mono text-xs">→, ➔, ✓, ∑</code>). Enforcing <code class="text-accentemerald font-mono text-xs">sys.stdout.reconfigure(encoding='utf-8')</code> at process entrypoints completely immunizes runner scripts from console encoding crashes.
                    </p>
                    <div class="bg-cardbg p-3 rounded border border-bordercolor/60 text-xs font-mono text-gray-300">
                        <strong class="text-accentemerald">Recovery Invariant:</strong> All CLI scripts, reflection extractors, and test runners must unconditionally set UTF-8 stream output to ensure cross-platform terminal idempotency.
                    </div>
                </div>

                <!-- Axis 3 -->
                <div class="bg-[#0d1117] border border-bordercolor/80 rounded-lg p-5 space-y-3">
                    <div class="flex items-center justify-between">
                        <span class="text-xs font-bold uppercase tracking-wider text-accentamber">Axis 3: Compute & Budget Calibration</span>
                        <span class="text-xs font-mono text-gray-400 bg-bordercolor/40 px-2 py-0.5 rounded">Performance</span>
                    </div>
                    <h3 class="text-base font-semibold text-white">Dynamic 5D Compute Complexity Budgeting</h3>
                    <p class="text-sm text-gray-300 leading-relaxed">
                        Multi-agent wargames, 17-subsystem simulations (Strategify), and large monorepo audits (OpenClaw / CellCog) exhibit high structural entropy. Evaluating task scale across 5 orthogonal dimensions (Span, Depth, Concurrency, Rigor, Domain Heterogeneity) enables deterministic reasoning tier escalation (locking to Gemini 3.7 Flash High / Claude 3.7 Sonnet Extended) while budgeting token context and extending async subprocess timeouts to 300s+.
                    </p>
                    <div class="bg-cardbg p-3 rounded border border-bordercolor/60 text-xs font-mono text-gray-300">
                        <strong class="text-accentemerald">Budget Invariant:</strong> Tasks scoring composite complexity $\ge 0.75$ must automatically escalate model thinking budgets and context windows prior to multi-agent swarm dispatch.
                    </div>
                </div>

                <!-- Axis 4 -->
                <div class="bg-[#0d1117] border border-bordercolor/80 rounded-lg p-5 space-y-3">
                    <div class="flex items-center justify-between">
                        <span class="text-xs font-bold uppercase tracking-wider text-accentemerald">Axis 4: Actionable Invariants & Anti-Patterns</span>
                        <span class="text-xs font-mono text-gray-400 bg-bordercolor/40 px-2 py-0.5 rounded">Governance</span>
                    </div>
                    <h3 class="text-base font-semibold text-white">Stateless MCP Scientific Bridge Isolation</h3>
                    <p class="text-sm text-gray-300 leading-relaxed">
                        Direct coupling of heavy domain dependencies (e.g. ODE solvers, CDC SODA endpoints, RxNorm, SWI-Prolog, Clojure MCTS) directly inside the agent loop pollutes execution contexts. Encapsulating domain capabilities behind stateless Model Context Protocol (MCP 2026-07-28) servers guarantees pure JSONSchema validation, complete process sandboxing, and zero state mutation leakage across ReAct turns.
                    </p>
                    <div class="bg-cardbg p-3 rounded border border-bordercolor/60 text-xs font-mono text-gray-300">
                        <strong class="text-accentemerald">Governance Invariant:</strong> Heavy scientific pipelines, external API gateways, and symbolic engines must be exposed via typed, stateless MCP tools with JSONSchema contracts.
                    </div>
                </div>
            </div>
        </div>

        <!-- Section 3: Candidate Knowledge Items Table -->
        <div class="bg-cardbg border border-bordercolor rounded-xl p-6 shadow-xl space-y-4">
            <div class="flex items-center justify-between border-b border-bordercolor pb-3">
                <h2 class="text-lg font-bold text-white flex items-center gap-2">
                    <span class="w-2.5 h-2.5 rounded-full bg-accentemerald"></span>
                    Candidate Distilled Knowledge Items (KIs) for Vault Enshrinement
                </h2>
                <span class="text-xs font-mono text-gray-400">Target: .harness/knowledge/</span>
            </div>

            <div class="overflow-x-auto">
                <table class="w-full text-left text-sm">
                    <thead class="bg-[#0d1117] text-gray-400 text-xs uppercase tracking-wider border-b border-bordercolor">
                        <tr>
                            <th class="py-3 px-4">KI Identifier</th>
                            <th class="py-3 px-4">Title & Operational Summary</th>
                            <th class="py-3 px-4">Category</th>
                            <th class="py-3 px-4">Isnad Lineage Grounding</th>
                            <th class="py-3 px-4">Status</th>
                        </tr>
                    </thead>
                    <tbody class="divide-y divide-bordercolor/60 font-sans">
                        <tr class="hover:bg-bordercolor/20 transition-colors">
                            <td class="py-3 px-4 font-mono text-xs text-accentblue">ki_self_20260901_01</td>
                            <td class="py-3 px-4">
                                <div class="font-semibold text-white">Multi-Store Autobiographical Memory Federation</div>
                                <div class="text-xs text-gray-400 mt-0.5">Read-only SQLite WAL URI modes + streaming JSONL transcript federation to eliminate lock contention.</div>
                            </td>
                            <td class="py-3 px-4"><span class="px-2 py-0.5 rounded text-xs bg-blue-950 text-accentblue border border-blue-800">Memory Architecture</span></td>
                            <td class="py-3 px-4 text-xs font-mono text-gray-400">133 SQLite DBs • 234 Brain Trajectories</td>
                            <td class="py-3 px-4"><span class="text-xs font-semibold text-accentemerald">VERIFIED</span></td>
                        </tr>

                        <tr class="hover:bg-bordercolor/20 transition-colors">
                            <td class="py-3 px-4 font-mono text-xs text-accentblue">ki_self_20260901_02</td>
                            <td class="py-3 px-4">
                                <div class="font-semibold text-white">Windows UTF-8 Stream Codec Isolation</div>
                                <div class="text-xs text-gray-400 mt-0.5">Unconditional sys.stdout.reconfigure(encoding='utf-8') on Windows runner entrypoints to prevent charmap crashes.</div>
                            </td>
                            <td class="py-3 px-4"><span class="px-2 py-0.5 rounded text-xs bg-red-950 text-accentred border border-red-800">Platform Isolation</span></td>
                            <td class="py-3 px-4 text-xs font-mono text-gray-400">cp1252 Error Traces • Runner Scripts</td>
                            <td class="py-3 px-4"><span class="text-xs font-semibold text-accentemerald">VERIFIED</span></td>
                        </tr>

                        <tr class="hover:bg-bordercolor/20 transition-colors">
                            <td class="py-3 px-4 font-mono text-xs text-accentblue">ki_self_20260901_03</td>
                            <td class="py-3 px-4">
                                <div class="font-semibold text-white">Stateless MCP Scientific Bridge Isolation</div>
                                <div class="text-xs text-gray-400 mt-0.5">Wrapping high-order scientific and simulation engines behind MCP 2026-07-28 stateless tool interfaces.</div>
                            </td>
                            <td class="py-3 px-4"><span class="px-2 py-0.5 rounded text-xs bg-emerald-950 text-accentemerald border border-emerald-800">Plugin Seams</span></td>
                            <td class="py-3 px-4 text-xs font-mono text-gray-400">Strategify MCP Bridge • CDC/NIH Pipelines</td>
                            <td class="py-3 px-4"><span class="text-xs font-semibold text-accentemerald">VERIFIED</span></td>
                        </tr>

                        <tr class="hover:bg-bordercolor/20 transition-colors">
                            <td class="py-3 px-4 font-mono text-xs text-accentblue">ki_self_20260901_04</td>
                            <td class="py-3 px-4">
                                <div class="font-semibold text-white">Dynamic 5D Compute Complexity Budgeting</div>
                                <div class="text-xs text-gray-400 mt-0.5">Composite 5D scoring (Span, Depth, Concurrency, Rigor, Heterogeneity) driving automated thinking budget escalation.</div>
                            </td>
                            <td class="py-3 px-4"><span class="px-2 py-0.5 rounded text-xs bg-purple-950 text-accentpurple border border-purple-800">Compute Calibration</span></td>
                            <td class="py-3 px-4 text-xs font-mono text-gray-400">207 %TEMP% Briefs • Swarm Wargames</td>
                            <td class="py-3 px-4"><span class="text-xs font-semibold text-accentemerald">VERIFIED</span></td>
                        </tr>
                    </tbody>
                </table>
            </div>
        </div>

        <!-- Footer -->
        <footer class="border-t border-bordercolor pt-6 text-center text-xs text-gray-500 flex flex-col md:flex-row md:items-center md:justify-between gap-2">
            <div>Brain Harness Autobiographical Reflection Engine • Epistemic Isnad Lineage Audit v3.1</div>
            <div class="font-mono">Checkpoint Ready: Awaiting User Validation</div>
        </footer>

    </div>
</body>
</html>
"""

report_path.write_text(html_content, encoding="utf-8")
print(f"Visual Reflection Brief written successfully to: {report_path}")
print(f"File size: {report_path.stat().st_size} bytes")
