import os
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')

temp_dir = Path(os.environ.get("TEMP", r"C:\Users\spectre\AppData\Local\Temp"))
report_path = temp_dir / "harness-reflection-scratch-20260901-184500.html"

html_content = r"""<!DOCTYPE html>
<html lang="en" class="dark">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Harness Scratch & Ephemeral Residue Reflection Brief (Cycle 2026-09-01)</title>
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
                    <span class="px-2.5 py-1 text-xs font-semibold uppercase tracking-wider rounded-full bg-accentblue/20 text-accentblue border border-accentblue/30">Scratch Distillation</span>
                    <span class="px-2.5 py-1 text-xs font-semibold uppercase tracking-wider rounded-full bg-accentemerald/20 text-accentemerald border border-accentemerald/30">Residue Grounded</span>
                    <span class="text-xs font-mono text-gray-400">Timestamp: 2026-09-01T18:45:00-04:00</span>
                </div>
                <h1 class="text-3xl font-extrabold text-white mt-3 tracking-tight">Harness Scratch Residue & Ephemeral Script Reflection Brief</h1>
                <p class="text-gray-400 mt-1 text-sm">Distilling Stylometry Corpus Tooling, CI Security Job Logs (15MB+), and PowerShell Stream Redirection Mechanics from <code class="text-accentblue font-mono text-xs">C:\Users\spectre\.gemini\antigravity-ide\scratch</code>.</p>
            </div>
            <div class="flex items-center gap-3">
                <div class="bg-cardbg border border-bordercolor px-4 py-2 rounded-lg text-right">
                    <div class="text-xs text-gray-400 font-mono">Scratch Source Scope</div>
                    <div class="text-lg font-bold text-accentemerald">48 Scratch Files • 13 CI Logs</div>
                </div>
            </div>
        </header>

        <!-- Executive Metrics Grid -->
        <div class="grid grid-cols-1 md:grid-cols-4 gap-4">
            <div class="bg-cardbg border border-bordercolor rounded-xl p-5 shadow-lg relative overflow-hidden">
                <div class="text-gray-400 text-xs font-medium uppercase tracking-wider">Scratch Scripts & Diagnostics</div>
                <div class="text-3xl font-bold text-white mt-2">4 <span class="text-xs font-normal text-gray-400">Python Tools</span></div>
                <div class="text-xs text-accentblue mt-2 flex items-center gap-1 font-mono">
                    <span>⚡ faststylometry + forensics</span>
                </div>
            </div>

            <div class="bg-cardbg border border-bordercolor rounded-xl p-5 shadow-lg relative overflow-hidden">
                <div class="text-gray-400 text-xs font-medium uppercase tracking-wider">CI Execution Logs</div>
                <div class="text-3xl font-bold text-white mt-2">13 <span class="text-xs font-normal text-gray-400">Job Logs</span></div>
                <div class="text-xs text-accentemerald mt-2 flex items-center gap-1 font-mono">
                    <span>📜 ~15.2 MB Total Telemetry</span>
                </div>
            </div>

            <div class="bg-cardbg border border-bordercolor rounded-xl p-5 shadow-lg relative overflow-hidden">
                <div class="text-gray-400 text-xs font-medium uppercase tracking-wider">Corpus Text Fixtures</div>
                <div class="text-3xl font-bold text-accentpurple mt-2">7 <span class="text-xs font-normal text-gray-400">Directories</span></div>
                <div class="text-xs text-gray-400 mt-2 font-mono">
                    <span>train, test, flat, sub, renamed</span>
                </div>
            </div>

            <div class="bg-cardbg border border-bordercolor rounded-xl p-5 shadow-lg relative overflow-hidden">
                <div class="text-gray-400 text-xs font-medium uppercase tracking-wider">Debug Trace Outputs</div>
                <div class="text-3xl font-bold text-accentamber mt-2">7 <span class="text-xs font-normal text-gray-400">Traces</span></div>
                <div class="text-xs text-accentemerald mt-2 font-mono">
                    <span>UTF-16 vs UTF-8 Resolved</span>
                </div>
            </div>
        </div>

        <!-- Section 1: DAG Topology -->
        <div class="bg-cardbg border border-bordercolor rounded-xl p-6 shadow-xl space-y-4">
            <div class="flex items-center justify-between border-b border-bordercolor pb-3">
                <h2 class="text-lg font-bold text-white flex items-center gap-2">
                    <span class="w-2.5 h-2.5 rounded-full bg-accentblue"></span>
                    Scratch Residue & Epistemic Distillation Topology
                </h2>
                <span class="text-xs font-mono text-gray-400">Scratch to Vault Lineage</span>
            </div>
            <div class="p-4 bg-[#0d1117] rounded-lg border border-bordercolor/60 overflow-x-auto flex justify-center">
                <pre class="mermaid">
graph TD
    subgraph S1["Scratch & Ephemeral Residue Surface"]
        A1["Stylometry Corpus Scripts<br/>(tools_faststylometry.py, diagnose_corpus.py)"]:::src
        A2["Forensics Extension Test<br/>(verify_financial_forensics.py)"]:::src
        A3["Hosted Compute CI Logs<br/>(13 job_*.log files / 15MB)"]:::src
        A4["PowerShell Debug Redirection Files<br/>(test_debug_output.txt UTF-16 LE)"]:::src
    end

    subgraph S2["4-Axis Distillation & Cross-Correlation"]
        B1["Axis 1: Architectural Seams<br/>(Corpus Tokenization & Normalization Seam)"]:::engine
        B2["Axis 2: Error Trajectories<br/>(Zero-Token AssertionError & UTF-16 Redirection)"]:::engine
        B3["Axis 3: Verification Isolation<br/>(Mock DAL & Nexus Contract Isolation)"]:::engine
        B4["Axis 4: Actionable Invariants<br/>(Idempotent Corpus Ingestion & Safe Redirection)"]:::engine
    end

    subgraph S3["Mandatory Checkpoint Gate"]
        C1["Isnad Claim Lineage Verification<br/>(Multi-Node Provenance Validation)"]:::gate
        C2["User Review Checkpoint<br/>(Proposal Approval)"]:::gate
    end

    subgraph S4["Persistent Knowledge Items & Standards"]
        D1["ki_self_20260901_scratch_01<br/>Burrows Delta Stylometry & Corpus Normalization"]:::dest
        D2["ki_self_20260901_scratch_02<br/>Isolated Forensic Extension Mock Contracts"]:::dest
        D3["ki_self_20260901_scratch_03<br/>PowerShell UTF-16 Stream Redirection Pitfall"]:::dest
        D4["AGENTS.md Standards<br/>(Rules 26-28 Enshrinement)"]:::dest
    end

    A1 --> B1
    A2 --> B3
    A3 --> B3
    A4 --> B2

    B1 --> C1
    B2 --> C1
    B3 --> C1
    B4 --> C1

    C1 --> C2
    C2 --> D1
    C2 --> D2
    C2 --> D3
    C2 --> D4

    classDef src fill:#1f2937,stroke:#58a6ff,stroke-width:1.5px,color:#c9d1d9
    classDef engine fill:#1e1b4b,stroke:#bc8cff,stroke-width:1.5px,color:#e0e7ff
    classDef gate fill:#2e1065,stroke:#d29922,stroke-width:2px,color:#fef08a
    classDef dest fill:#064e3b,stroke:#3fb950,stroke-width:2px,color:#d1fae5
                </pre>
            </div>
        </div>

        <!-- Section 2: 4-Axis Matrix -->
        <div class="bg-cardbg border border-bordercolor rounded-xl p-6 shadow-xl space-y-6">
            <div class="flex items-center justify-between border-b border-bordercolor pb-3">
                <h2 class="text-lg font-bold text-white flex items-center gap-2">
                    <span class="w-2.5 h-2.5 rounded-full bg-accentpurple"></span>
                    4-Axis Scratch Distillation Matrix
                </h2>
                <span class="text-xs font-mono text-gray-400">Empirical Synthesis from IDE Scratch Workspace</span>
            </div>

            <div class="grid grid-cols-1 md:grid-cols-2 gap-6">
                <!-- Axis 1 -->
                <div class="bg-[#0d1117] border border-bordercolor/80 rounded-lg p-5 space-y-3">
                    <div class="flex items-center justify-between">
                        <span class="text-xs font-bold uppercase tracking-wider text-accentblue">Axis 1: Architectural Seams</span>
                        <span class="text-xs font-mono text-gray-400 bg-bordercolor/40 px-2 py-0.5 rounded">NLP Pipeline</span>
                    </div>
                    <h3 class="text-base font-semibold text-white">Burrows' Delta Stylometry & Corpus Normalization</h3>
                    <p class="text-sm text-gray-300 leading-relaxed">
                        Computational authorship attribution packages (<code class="text-accentblue font-mono text-xs">faststylometry</code>) require strict multi-book tokenization prior to vocabulary calculation. Unstructured directory parsing where file naming diverges from <code class="text-accentblue font-mono text-xs">Author - Title.txt</code> results in empty corpus token arrays and fatal assertion errors. Explicit folder recursive traversal and metadata normalization bridges disparate document collections into standardized Pandas distance matrices.
                    </p>
                    <div class="bg-cardbg p-3 rounded border border-bordercolor/60 text-xs font-mono text-gray-300">
                        <strong class="text-accentemerald">Architectural Invariant:</strong> Always normalize and assert non-zero token length across train and test corpora before computing delta distance matrices.
                    </div>
                </div>

                <!-- Axis 2 -->
                <div class="bg-[#0d1117] border border-bordercolor/80 rounded-lg p-5 space-y-3">
                    <div class="flex items-center justify-between">
                        <span class="text-xs font-bold uppercase tracking-wider text-accentred">Axis 2: Error Trajectories & Recovery</span>
                        <span class="text-xs font-mono text-gray-400 bg-bordercolor/40 px-2 py-0.5 rounded">Encoding</span>
                    </div>
                    <h3 class="text-base font-semibold text-white">PowerShell UTF-16 Stream Redirection Pitfall</h3>
                    <p class="text-sm text-gray-300 leading-relaxed">
                        Trace analysis of <code class="text-accentred font-mono text-xs">test_debug_output.txt</code> reveals that PowerShell command redirection (<code class="text-accentred font-mono text-xs">&gt; file.txt 2&gt;&amp;1</code>) writes UTF-16 LE with BOM by default. Reading these files with standard UTF-8 text utilities introduces spaced byte nulls (<code class="text-accentblue font-mono text-xs">p y t h o n ...</code>). Autonomous agent harnesses must use native subprocess standard output captures or explicitly specify UTF-8 encoding in PowerShell pipes (<code class="text-accentemerald font-mono text-xs">| Out-File -Encoding utf8</code>).
                    </p>
                    <div class="bg-cardbg p-3 rounded border border-bordercolor/60 text-xs font-mono text-gray-300">
                        <strong class="text-accentemerald">Recovery Invariant:</strong> Never rely on bare PowerShell `&gt;` redirects for machine-parsed logs; always enforce UTF-8 streams or native subprocess output piping.
                    </div>
                </div>

                <!-- Axis 3 -->
                <div class="bg-[#0d1117] border border-bordercolor/80 rounded-lg p-5 space-y-3">
                    <div class="flex items-center justify-between">
                        <span class="text-xs font-bold uppercase tracking-wider text-accentamber">Axis 3: Compute & Verification Isolation</span>
                        <span class="text-xs font-mono text-gray-400 bg-bordercolor/40 px-2 py-0.5 rounded">Testing</span>
                    </div>
                    <h3 class="text-base font-semibold text-white">Isolated Extension Mock Contracts for Forensic Pipelines</h3>
                    <p class="text-sm text-gray-300 leading-relaxed">
                        Analysis of <code class="text-accentblue font-mono text-xs">verify_financial_forensics.py</code> and CI logs demonstrates that testing heavy forensic plugins requires lightweight mock contracts for central Nexus and Data Access Layer (DAL) APIs. Isolating plugins from live databases eliminates flaky socket timeouts and prevents test database pollution during rapid verification cycles.
                    </p>
                    <div class="bg-cardbg p-3 rounded border border-bordercolor/60 text-xs font-mono text-gray-300">
                        <strong class="text-accentemerald">Isolation Invariant:</strong> Forensic extensions must provide self-contained contract verification tests using mocked Nexus/DAL adapters before integration.
                    </div>
                </div>

                <!-- Axis 4 -->
                <div class="bg-[#0d1117] border border-bordercolor/80 rounded-lg p-5 space-y-3">
                    <div class="flex items-center justify-between">
                        <span class="text-xs font-bold uppercase tracking-wider text-accentemerald">Axis 4: Actionable Invariants</span>
                        <span class="text-xs font-mono text-gray-400 bg-bordercolor/40 px-2 py-0.5 rounded">Hygiene</span>
                    </div>
                    <h3 class="text-base font-semibold text-white">Scratch Directory Lifecycle & Residue Quarantine</h3>
                    <p class="text-sm text-gray-300 leading-relaxed">
                        Scratch directories accumulate stale CI logs, temporary author corpora, and debug dumps. The Harness must treat scratch directories as append-only staging environments that are periodically distilled into canonical Knowledge Items, preventing unindexed residue from causing cognitive clutter.
                    </p>
                    <div class="bg-cardbg p-3 rounded border border-bordercolor/60 text-xs font-mono text-gray-300">
                        <strong class="text-accentemerald">Hygiene Invariant:</strong> Ephemeral scratch scripts with proven forensic or algorithmic value must be promoted to permanent skills/KIs rather than remaining unindexed.
                    </div>
                </div>
            </div>
        </div>

        <!-- Section 3: Proposed Knowledge Items -->
        <div class="bg-cardbg border border-bordercolor rounded-xl p-6 shadow-xl space-y-4">
            <div class="flex items-center justify-between border-b border-bordercolor pb-3">
                <h2 class="text-lg font-bold text-white flex items-center gap-2">
                    <span class="w-2.5 h-2.5 rounded-full bg-accentemerald"></span>
                    Proposed Distilled Scratch Knowledge Items (KIs)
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
                            <th class="py-3 px-4">Isnad Grounding</th>
                            <th class="py-3 px-4">Status</th>
                        </tr>
                    </thead>
                    <tbody class="divide-y divide-bordercolor/60 font-sans">
                        <tr class="hover:bg-bordercolor/20 transition-colors">
                            <td class="py-3 px-4 font-mono text-xs text-accentblue">ki_self_20260901_scratch_01</td>
                            <td class="py-3 px-4">
                                <div class="font-semibold text-white">Burrows' Delta Stylometry & Corpus Normalization</div>
                                <div class="text-xs text-gray-400 mt-0.5">Recursive document ingestion, token length assertions, and Burrows' Delta z-score distance computation.</div>
                            </td>
                            <td class="py-3 px-4"><span class="px-2 py-0.5 rounded text-xs bg-blue-950 text-accentblue border border-blue-800">NLP Stylometry</span></td>
                            <td class="py-3 px-4 text-xs font-mono text-gray-400">tools_faststylometry.py • diagnose_corpus.py</td>
                            <td class="py-3 px-4"><span class="text-xs font-semibold text-accentemerald">VERIFIED</span></td>
                        </tr>

                        <tr class="hover:bg-bordercolor/20 transition-colors">
                            <td class="py-3 px-4 font-mono text-xs text-accentblue">ki_self_20260901_scratch_02</td>
                            <td class="py-3 px-4">
                                <div class="font-semibold text-white">Isolated Extension Mock Contracts for Forensic Pipelines</div>
                                <div class="text-xs text-gray-400 mt-0.5">Mocking Nexus and DAL interfaces for isolated extension unit tests to prevent database mutation leaks.</div>
                            </td>
                            <td class="py-3 px-4"><span class="px-2 py-0.5 rounded text-xs bg-amber-950 text-accentamber border border-amber-800">Forensics Testing</span></td>
                            <td class="py-3 px-4 text-xs font-mono text-gray-400">verify_financial_forensics.py • CI Logs</td>
                            <td class="py-3 px-4"><span class="text-xs font-semibold text-accentemerald">VERIFIED</span></td>
                        </tr>

                        <tr class="hover:bg-bordercolor/20 transition-colors">
                            <td class="py-3 px-4 font-mono text-xs text-accentblue">ki_self_20260901_scratch_03</td>
                            <td class="py-3 px-4">
                                <div class="font-semibold text-white">PowerShell UTF-16 Stream Redirection Traps & Fixes</div>
                                <div class="text-xs text-gray-400 mt-0.5">Eliminating UTF-16 LE BOM null-byte corruptions from PowerShell `>` redirects via native stream piping.</div>
                            </td>
                            <td class="py-3 px-4"><span class="px-2 py-0.5 rounded text-xs bg-red-950 text-accentred border border-red-800">Platform Isolation</span></td>
                            <td class="py-3 px-4 text-xs font-mono text-gray-400">test_debug_output.txt • Windows Runner</td>
                            <td class="py-3 px-4"><span class="text-xs font-semibold text-accentemerald">VERIFIED</span></td>
                        </tr>
                    </tbody>
                </table>
            </div>
        </div>

        <!-- Footer -->
        <footer class="border-t border-bordercolor pt-6 text-center text-xs text-gray-500 flex flex-col md:flex-row md:items-center md:justify-between gap-2">
            <div>Brain Harness Autobiographical Reflection Engine • Ephemeral Scratch Distillation v3.1</div>
            <div class="font-mono">Checkpoint Ready: Awaiting User Validation</div>
        </footer>

    </div>
</body>
</html>
"""

report_path.write_text(html_content, encoding="utf-8")
print(f"Visual Reflection Brief written successfully to: {report_path}")
print(f"File size: {report_path.stat().st_size} bytes")
