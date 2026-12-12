import os
from pathlib import Path

temp_dir = Path(os.environ.get("TEMP", "C:/Users/spectre/AppData/Local/Temp"))
timestamp = "20260831-231500"

# 1. Compute Assessor Brief
compute_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Compute & Model Assessor Brief - Strategify Codebase Audit</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&family=JetBrains+Mono:wght@400;500;600&display=swap" rel="stylesheet">
  <script>
    tailwind.config = {{
      theme: {{
        extend: {{
          fontFamily: {{
            sans: ['Inter', 'sans-serif'],
            mono: ['JetBrains Mono', 'monospace'],
          }}
        }}
      }}
    }};
    mermaid.initialize({{
      startOnLoad: true,
      theme: 'dark',
      themeVariables: {{
        darkMode: true,
        background: '#161b22',
        primaryColor: '#238636',
        primaryTextColor: '#f0f6fc',
        primaryBorderColor: '#30363d',
        lineColor: '#58a6ff',
        secondaryColor: '#1f6feb',
        tertiaryColor: '#21262d'
      }}
    }});
  </script>
  <style>
    body {{ background-color: #0d1117; color: #c9d1d9; font-family: 'Inter', sans-serif; }}
    .glass-card {{ background: rgba(22, 27, 34, 0.85); backdrop-filter: blur(12px); border: 1px solid #30363d; }}
    .glass-card-hover:hover {{ border-color: #58a6ff; transition: all 0.2s ease-in-out; }}
  </style>
</head>
<body class="p-6 md:p-10 max-w-7xl mx-auto">
  <!-- Header -->
  <header class="border-b border-[#30363d] pb-6 mb-8 flex flex-col md:flex-row md:items-center md:justify-between gap-4">
    <div>
      <div class="flex items-center gap-3">
        <span class="px-2.5 py-1 text-xs font-mono font-semibold bg-purple-900/60 text-purple-300 border border-purple-700/60 rounded-md">COMPUTE ASSESSOR</span>
        <span class="text-xs font-mono text-gray-400">Target: D:\GitHub\projects\Strategify</span>
      </div>
      <h1 class="text-3xl font-bold text-white mt-2 tracking-tight">Compute Complexity & Model Routing Brief</h1>
      <p class="text-sm text-gray-400 mt-1">Multi-dimensional cognitive scoring and token economics calibration for Strategify simulation harness</p>
    </div>
    <div class="flex flex-wrap items-center gap-3">
      <div class="px-4 py-2 rounded-xl bg-[#161b22] border border-emerald-500/40 text-right">
        <div class="text-xs text-gray-400 font-mono">Assessed Tier</div>
        <div class="text-lg font-bold text-emerald-400 font-mono">HIGH_REASONING</div>
      </div>
      <div class="px-4 py-2 rounded-xl bg-[#161b22] border border-blue-500/40 text-right">
        <div class="text-xs text-gray-400 font-mono">Composite Score</div>
        <div class="text-lg font-bold text-blue-400 font-mono">0.78 / 1.00</div>
      </div>
    </div>
  </header>

  <!-- 5D Complexity Breakdown & Model Allocation -->
  <div class="grid grid-cols-1 lg:grid-cols-3 gap-6 mb-8">
    <!-- 5D Dimensional Vector -->
    <div class="glass-card rounded-2xl p-6 shadow-xl lg:col-span-2">
      <h2 class="text-lg font-semibold text-white mb-4 flex items-center justify-between">
        <span>5-Dimensional Complexity Vector</span>
        <span class="text-xs font-mono text-gray-400">Profile: <span class="text-purple-400 font-semibold">simulation-orchestration</span></span>
      </h2>
      
      <div class="space-y-4">
        <!-- Ambiguity -->
        <div>
          <div class="flex justify-between text-xs font-mono mb-1">
            <span class="text-gray-300">Solution Ambiguity & Strategic Branching (`ambiguity`)</span>
            <span class="text-amber-400 font-semibold">0.40 (Moderate)</span>
          </div>
          <div class="w-full bg-[#21262d] rounded-full h-2.5 overflow-hidden">
            <div class="bg-amber-500 h-2.5 rounded-full" style="width: 40%"></div>
          </div>
          <p class="text-xs text-gray-400 mt-1">Structured agent interfaces, FastAPI schemas, and SubsystemRegistry, but high game-theoretic branching and counterfactual exploration.</p>
        </div>

        <!-- Span -->
        <div>
          <div class="flex justify-between text-xs font-mono mb-1">
            <span class="text-gray-300">Context Span & Architectural Layers (`span`)</span>
            <span class="text-rose-400 font-semibold">0.95 (Very High)</span>
          </div>
          <div class="w-full bg-[#21262d] rounded-full h-2.5 overflow-hidden">
            <div class="bg-rose-500 h-2.5 rounded-full" style="width: 95%"></div>
          </div>
          <p class="text-xs text-gray-400 mt-1">20 Python subpackages (agents, sim, logic, hypergraph, economics, osint, rl, viz, web), React-Leaflet frontend, SWI-Prolog engine, Clojure MCTS, MCP bridge.</p>
        </div>

        <!-- Depth -->
        <div>
          <div class="flex justify-between text-xs font-mono mb-1">
            <span class="text-gray-300">Algorithmic Depth & Multi-Domain Models (`depth`)</span>
            <span class="text-purple-400 font-semibold">0.88 (High)</span>
          </div>
          <div class="w-full bg-[#21262d] rounded-full h-2.5 overflow-hidden">
            <div class="bg-purple-500 h-2.5 rounded-full" style="width: 88%"></div>
          </div>
          <p class="text-xs text-gray-400 mt-1">Nash equilibrium solvers, betweenness centrality chokepoints, VAR/Granger econometrics, SEIR ODE parameter fitting, N-ary hyperedges, Borda count voting.</p>
        </div>

        <!-- Rigor -->
        <div>
          <div class="flex justify-between text-xs font-mono mb-1">
            <span class="text-gray-300">Execution Rigor & Verification Gates (`rigor`)</span>
            <span class="text-blue-400 font-semibold">0.85 (High)</span>
          </div>
          <div class="w-full bg-[#21262d] rounded-full h-2.5 overflow-hidden">
            <div class="bg-blue-500 h-2.5 rounded-full" style="width: 85%"></div>
          </div>
          <p class="text-xs text-gray-400 mt-1">85+ test suites, strict 80% coverage fail-under gate, ruff/mypy/bandit linting, reproducible random seeds (42), support enumeration tie-breaking.</p>
        </div>

        <!-- Concurrency -->
        <div>
          <div class="flex justify-between text-xs font-mono mb-1">
            <span class="text-gray-300">Concurrency & Multi-Agent Scheduling (`concurrency`)</span>
            <span class="text-emerald-400 font-semibold">0.80 (High)</span>
          </div>
          <div class="w-full bg-[#21262d] rounded-full h-2.5 overflow-hidden">
            <div class="bg-emerald-500 h-2.5 rounded-full" style="width: 80%"></div>
          </div>
          <p class="text-xs text-gray-400 mt-1">Mesa RandomActivation step scheduling, FastAPI async WebSockets, live OSINT polling pipelines, background worker subprocesses.</p>
        </div>
      </div>
    </div>

    <!-- Token Economics & Model Tier Card -->
    <div class="glass-card rounded-2xl p-6 shadow-xl flex flex-col justify-between">
      <div>
        <h2 class="text-lg font-semibold text-white mb-4">Token Economics & Budget</h2>
        
        <div class="space-y-4">
          <div class="p-3.5 bg-[#0d1117] rounded-xl border border-[#30363d]">
            <div class="text-xs text-gray-400 font-mono">Primary Model Recommendation</div>
            <div class="text-base font-bold text-white mt-0.5">Gemini 3.7 Flash</div>
            <div class="text-xs text-emerald-400 font-mono mt-0.5">Thinking Budget: HIGH (16,384 tokens)</div>
          </div>

          <div class="p-3.5 bg-[#0d1117] rounded-xl border border-[#30363d]">
            <div class="text-xs text-gray-400 font-mono">Peer Reasoning Models</div>
            <div class="text-sm font-semibold text-gray-200 mt-0.5">Claude 3.7 Sonnet (16k thinking)</div>
            <div class="text-xs text-gray-400 font-mono">OpenAI o3-mini (effort: high) | DeepSeek-R1</div>
          </div>

          <div class="grid grid-cols-2 gap-3 pt-1">
            <div class="p-3 bg-[#0d1117] rounded-xl border border-[#30363d]">
              <div class="text-[11px] text-gray-400 font-mono">Est. Cost / Query</div>
              <div class="text-sm font-bold text-emerald-400 font-mono">~$0.0125 USD</div>
            </div>
            <div class="p-3 bg-[#0d1117] rounded-xl border border-[#30363d]">
              <div class="text-[11px] text-gray-400 font-mono">Latency (p50 / p95)</div>
              <div class="text-sm font-bold text-blue-400 font-mono">4.1s / 10.8s</div>
            </div>
          </div>
        </div>
      </div>

      <div class="mt-4 pt-4 border-t border-[#30363d] text-xs text-gray-400">
        <span class="text-emerald-400 font-semibold">✓ Calibration Invariant</span>: Model reasoning tier locked to High to navigate cross-language logic bridges (SWI-Prolog, Clojure MCTS, PettingZoo RL) without semantic drift.
      </div>
    </div>
  </div>

  <!-- Routing Decision DAG -->
  <div class="glass-card rounded-2xl p-6 shadow-xl mb-8">
    <h2 class="text-lg font-semibold text-white mb-4">Model Routing & Escalation Decision DAG</h2>
    <div class="mermaid">
      graph TD
        A["Target Repository: Strategify"] --> B["Compute & Surface Assessor"]
        B --> C{{"Complexity Assessment"}}
        C -->|"Score >= 0.70 (0.78)"| D["Tier: High Reasoning"]
        C -->|"0.40 - 0.69"| E["Tier: Balanced Agentic"]
        C -->|"< 0.40"| F["Tier: High Throughput"]

        D --> G["Gemini 3.7 Flash (HIGH Thinking)"]
        D --> H["Claude 3.7 Sonnet (16k Thinking)"]
        D --> I["OpenAI o3-mini (High Effort)"]

        G --> J["Simulation Step & Swarm Deliberation"]
        J --> K{{"Verification Gate (Pytest & Invariants)"}}
        K -->|"Pass (>=80% Cov)"| L["Lineage Commit & Knowledge Item Vault"]
        K -->|"Fail / Deviation"| M["Dynamic Heuristic Fallback & Swarm Retry"]
        M --> G

        classDef highlight fill:#238636,stroke:#2ea043,color:#fff;
        classDef model fill:#1f6feb,stroke:#388bfd,color:#fff;
        class D,G highlight;
        class H,I model;
    </div>
  </div>

  <!-- Live Provider Payload Studio -->
  <div class="glass-card rounded-2xl p-6 shadow-xl">
    <div class="flex flex-col md:flex-row md:items-center justify-between gap-4 mb-4">
      <div>
        <h2 class="text-lg font-semibold text-white">Live Provider Payload Studio</h2>
        <p class="text-xs text-gray-400">Pre-calibrated API request configurations for multi-domain simulation and agent swarm execution</p>
      </div>
      <div class="flex flex-wrap gap-2" id="provider-tabs">
        <button onclick="switchTab('gemini')" id="tab-gemini" class="px-3 py-1.5 text-xs font-mono rounded-lg bg-purple-600 text-white font-semibold transition">Google Gemini</button>
        <button onclick="switchTab('anthropic')" id="tab-anthropic" class="px-3 py-1.5 text-xs font-mono rounded-lg bg-[#21262d] text-gray-300 hover:text-white transition">Anthropic Claude</button>
        <button onclick="switchTab('openai')" id="tab-openai" class="px-3 py-1.5 text-xs font-mono rounded-lg bg-[#21262d] text-gray-300 hover:text-white transition">OpenAI o-Series</button>
        <button onclick="switchTab('ollama')" id="tab-ollama" class="px-3 py-1.5 text-xs font-mono rounded-lg bg-[#21262d] text-gray-300 hover:text-white transition">Ollama (Local)</button>
      </div>
    </div>

    <!-- Tab Contents -->
    <div class="relative bg-[#0d1117] rounded-xl border border-[#30363d] p-4 font-mono text-xs overflow-x-auto">
      <pre id="payload-display" class="text-emerald-400 leading-relaxed"></pre>
      <button onclick="copyPayload()" class="absolute top-3 right-3 px-3 py-1 bg-[#21262d] hover:bg-[#30363d] text-gray-300 text-xs rounded-md border border-[#30363d] transition">Copy JSON</button>
    </div>
  </div>

  <footer class="mt-8 text-center text-xs text-gray-500 font-mono">
    Generated by Brain Harness <span class="text-purple-400">compute-model-assessor</span> • 2026-08-31
  </footer>

  <script>
    const payloads = {{
      gemini: {{
        "model": "gemini-3.7-flash",
        "generationConfig": {{
          "temperature": 0.2,
          "maxOutputTokens": 65536,
          "thinkingConfig": {{
            "thinkingBudget": 16384
          }}
        }},
        "systemInstruction": {{
          "parts": [{{ "text": "Execute rigorous geopolitical simulation audit and multi-persona swarm deliberation for Strategify." }}]
        }}
      }},
      anthropic: {{
        "model": "claude-3-7-sonnet-20250219",
        "max_tokens": 32000,
        "temperature": 1.0,
        "thinking": {{
          "type": "enabled",
          "budget_tokens": 16000
        }},
        "system": "Execute rigorous geopolitical simulation audit and multi-persona swarm deliberation for Strategify."
      }},
      openai: {{
        "model": "o3-mini",
        "reasoning_effort": "high",
        "messages": [
          {{ "role": "system", "content": "Execute rigorous geopolitical simulation audit and multi-persona swarm deliberation for Strategify." }},
          {{ "role": "user", "content": "Analyze supply chain vulnerability and multilateral hypergraph defense pacts." }}
        ]
      }},
      ollama: {{
        "model": "llama3",
        "stream": false,
        "format": "json",
        "prompt": "Act as Defense Minister in Strategify wargame. Deliberate on military readiness and spectrum allocation."
      }}
    }};

    let currentProvider = 'gemini';

    function switchTab(provider) {{
      currentProvider = provider;
      document.querySelectorAll('#provider-tabs button').forEach(btn => {{
        btn.className = 'px-3 py-1.5 text-xs font-mono rounded-lg bg-[#21262d] text-gray-300 hover:text-white transition';
      }});
      document.getElementById('tab-' + provider).className = 'px-3 py-1.5 text-xs font-mono rounded-lg bg-purple-600 text-white font-semibold transition';
      document.getElementById('payload-display').textContent = JSON.stringify(payloads[provider], null, 2);
    }}

    function copyPayload() {{
      navigator.clipboard.writeText(JSON.stringify(payloads[currentProvider], null, 2));
      alert('Payload copied to clipboard!');
    }}

    // Initialize
    switchTab('gemini');
  </script>
</body>
</html>
"""

# 2. Data Topology Review Brief
topology_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Data Topology Review - Strategify Architectural Blast Radius</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&family=JetBrains+Mono:wght@400;500;600&display=swap" rel="stylesheet">
  <script>
    tailwind.config = {{
      theme: {{
        extend: {{
          fontFamily: {{
            sans: ['Inter', 'sans-serif'],
            mono: ['JetBrains Mono', 'monospace'],
          }}
        }}
      }}
    }};
    mermaid.initialize({{
      startOnLoad: true,
      theme: 'dark',
      themeVariables: {{
        darkMode: true,
        background: '#161b22',
        primaryColor: '#1f6feb',
        primaryTextColor: '#f0f6fc',
        primaryBorderColor: '#30363d',
        lineColor: '#58a6ff',
        secondaryColor: '#238636',
        tertiaryColor: '#21262d'
      }}
    }});
  </script>
  <style>
    body {{ background-color: #0d1117; color: #c9d1d9; font-family: 'Inter', sans-serif; }}
    .glass-card {{ background: rgba(22, 27, 34, 0.85); backdrop-filter: blur(12px); border: 1px solid #30363d; }}
  </style>
</head>
<body class="p-6 md:p-10 max-w-7xl mx-auto">
  <!-- Header -->
  <header class="border-b border-[#30363d] pb-6 mb-8 flex flex-col md:flex-row md:items-center md:justify-between gap-4">
    <div>
      <div class="flex items-center gap-3">
        <span class="px-2.5 py-1 text-xs font-mono font-semibold bg-blue-900/60 text-blue-300 border border-blue-700/60 rounded-md">DATA TOPOLOGY MAPPER</span>
        <span class="text-xs font-mono text-gray-400">Target: D:\GitHub\projects\Strategify</span>
      </div>
      <h1 class="text-3xl font-bold text-white mt-2 tracking-tight">Architectural Data Topology & Blast Radius</h1>
      <p class="text-sm text-gray-400 mt-1">Structural decomposition of Subsystem Registries, Multilateral Hypergraphs, and Supply Chain Networks</p>
    </div>
    <div>
      <span class="bg-emerald-900/60 text-emerald-300 text-xs px-3.5 py-1.5 rounded-full font-mono font-semibold border border-emerald-700/60">
        Topology: Hybrid (Dispatcher + Hypergraph + Swarm Fan-Out + Logic Bridge)
      </span>
    </div>
  </header>

  <!-- 4 Base Cognitive Topologies Mapping Grid -->
  <div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4 mb-8">
    <div class="glass-card rounded-xl p-4 border-l-4 border-l-blue-500">
      <div class="text-xs text-blue-400 font-mono font-semibold uppercase">1. Hash-Indexed Dispatcher</div>
      <div class="text-sm font-bold text-white mt-1">Subsystem & Analysis Registry</div>
      <p class="text-xs text-gray-400 mt-1"><code class="text-blue-300">O(1)</code> handler dispatch managing 17 simulation engines and analytical models (VAR, Granger, Louvain, Risk, Forecasting).</p>
    </div>
    <div class="glass-card rounded-xl p-4 border-l-4 border-l-purple-500">
      <div class="text-xs text-purple-400 font-mono font-semibold uppercase">2. N-ary Hypergraph & Directed Graph</div>
      <div class="text-sm font-bold text-white mt-1">Alliance & Supply Chain</div>
      <p class="text-xs text-gray-400 mt-1">Multi-state defense pacts in <code class="text-purple-300">HypergraphStore</code> and directed commodity trade graphs with betweenness centrality chokepoints.</p>
    </div>
    <div class="glass-card rounded-xl p-4 border-l-4 border-l-emerald-500">
      <div class="text-xs text-emerald-400 font-mono font-semibold uppercase">3. Fan-Out / Fan-In Swarm</div>
      <div class="text-sm font-bold text-white mt-1">4 Domain Ministers</div>
      <p class="text-xs text-gray-400 mt-1">Defense, Epidemiology, Finance, and Diplomacy personas deliberating via Ollama/OpenAI/heuristics with Borda/Majority voting.</p>
    </div>
    <div class="glass-card rounded-xl p-4 border-l-4 border-l-amber-500">
      <div class="text-xs text-amber-400 font-mono font-semibold uppercase">4. Cross-Language Logic Bridge</div>
      <div class="text-sm font-bold text-white mt-1">Prolog & Clojure MCTS</div>
      <p class="text-xs text-gray-400 mt-1">SWI-Prolog trait epistemology assertions and Clojure MCTS counterfactual timeline branching engines.</p>
    </div>
  </div>

  <!-- Topology Visualizations (Side-by-Side Mermaid) -->
  <div class="grid grid-cols-1 lg:grid-cols-2 gap-6 mb-8">
    <!-- Subsystem & Simulation Mesh -->
    <div class="glass-card rounded-2xl p-6 shadow-xl">
      <h2 class="text-base font-semibold text-white mb-2 flex items-center justify-between">
        <span>GeopolModel & SubsystemRegistry Mesh</span>
        <span class="text-xs font-mono text-blue-400">Dispatcher Topology</span>
      </h2>
      <div class="mermaid">
        graph TD
          GM["GeopolModel (Mesa Step Loop)"] --> SR["SubsystemRegistry"]
          
          subgraph Subsystems["Simulation Subsystems (17 Engines)"]
            SR --> TN["TradeNetwork / PopulationModel"]
            SR --> SC["SupplyChainEngine (Chokepoints)"]
            SR --> EL["EscalationLadder / CoalitionEngine"]
            SR --> DM["DiplomaticMemory / Signaling"]
            SR --> CE["ConflictEngine / EnvManager"]
            SR --> HE["HealthEngine / Epidemiological SEIR"]
            SR --> TD["TemporalDynamics / Propaganda"]
            SR --> PB["Prolog StrategicBridge (traits.pl)"]
          end

          GM --> AR["AnalysisRegistry (FastAPI Dispatch)"]
          AR --> VAR["VAR / Granger Handler"]
          AR --> COM["Louvain Community Handler"]
          AR --> RSK["Strategic Risk Handler"]

          classDef core fill:#161b22,stroke:#58a6ff,color:#fff;
          classDef sub fill:#1f6feb,stroke:#388bfd,color:#fff;
          class GM,SR,AR core;
          class TN,SC,EL,DM,CE,HE,TD,PB,VAR,COM,RSK sub;
      </div>
    </div>

    <!-- Swarm Deliberation & Hypergraph Alliances -->
    <div class="glass-card rounded-2xl p-6 shadow-xl">
      <h2 class="text-base font-semibold text-white mb-2 flex items-center justify-between">
        <span>Swarm Deliberation & Hypergraph Alliances</span>
        <span class="text-xs font-mono text-emerald-400">Fan-Out / Fan-In + Hypergraph</span>
      </h2>
      <div class="mermaid">
        graph TD
          WGE["MultiDomainWargameEngine Snapshot"] --> SS["StrategifySwarm Orchestrator"]
          
          subgraph SwarmPersonas["Domain Minister Personas (Fan-Out)"]
            SS --> P1["Defense (General Vance - 1.2x)"]
            SS --> P2["Epidemiology (Dr. Aris - 1.1x)"]
            SS --> P3["Finance (Minister Sterling - 1.0x)"]
            SS --> P4["Diplomacy (Ambassador Chen - 1.0x)"]
          end

          P1 --> AGG["Consensus & Voting Engine (Borda / Majority)"]
          P2 --> AGG
          P3 --> AGG
          P4 --> AGG

          AGG --> DR["SwarmDeliberationResult"]
          DR --> MAT["MultilateralAllianceTracker (Hyperedge Store)"]
          MAT --> GEXF["GEXF XML / Gephi Export"]

          classDef swarm fill:#161b22,stroke:#238636,color:#fff;
          classDef vote fill:#8957e5,stroke:#a371f7,color:#fff;
          class P1,P2,P3,P4,SS swarm;
          class AGG,DR,MAT,GEXF vote;
      </div>
    </div>
  </div>

  <!-- Blast Radius Impact Matrix Table -->
  <div class="glass-card rounded-2xl p-6 shadow-xl mb-8">
    <h3 class="text-base font-bold text-white uppercase tracking-wider mb-4 flex items-center justify-between">
      <span>Structural Blast Radius Impact Matrix</span>
      <span class="text-xs font-mono text-gray-400">Transitive Closure Analysis</span>
    </h3>
    <div class="overflow-x-auto">
      <table class="w-full text-left text-xs border-collapse">
        <thead>
          <tr class="border-b border-[#30363d] text-gray-400 font-mono">
            <th class="py-3 px-3">Vertex ID</th>
            <th class="py-3 px-3">Module Path</th>
            <th class="py-3 px-3">Topological Role</th>
            <th class="py-3 px-3">Direct Inbound / Outbound</th>
            <th class="py-3 px-3">Transitive Blast Radius</th>
            <th class="py-3 px-3">Risk Level</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-[#30363d] text-gray-300 font-sans">
          <tr class="hover:bg-[#1c2128] transition">
            <td class="py-3 px-3 font-mono text-blue-400">v_subsystem_registry</td>
            <td class="py-3 px-3 font-mono text-gray-300">strategify/sim/subsystem_registry.py</td>
            <td class="py-3 px-3">Simulation Lifecycle Coordinator</td>
            <td class="py-3 px-3">In: GeopolModel | Out: 17 Subsystems</td>
            <td class="py-3 px-3 font-mono text-rose-400">100% of simulation steps</td>
            <td class="py-3 px-3"><span class="px-2 py-0.5 rounded bg-rose-900/50 text-rose-300 border border-rose-700/50 font-mono">CRITICAL</span></td>
          </tr>
          <tr class="hover:bg-[#1c2128] transition">
            <td class="py-3 px-3 font-mono text-emerald-400">v_supply_chain</td>
            <td class="py-3 px-3 font-mono text-gray-300">strategify/economics/supply_chain.py</td>
            <td class="py-3 px-3">Trade & Chokepoint Risk Engine</td>
            <td class="py-3 px-3">In: SubsystemRegistry | Out: StateActorAgent economic capability</td>
            <td class="py-3 px-3 font-mono text-amber-400">Economic & Trade modeling</td>
            <td class="py-3 px-3"><span class="px-2 py-0.5 rounded bg-amber-900/50 text-amber-300 border border-amber-700/50 font-mono">HIGH</span></td>
          </tr>
          <tr class="hover:bg-[#1c2128] transition">
            <td class="py-3 px-3 font-mono text-purple-400">v_analysis_registry</td>
            <td class="py-3 px-3 font-mono text-gray-300">strategify/web/analysis_registry.py</td>
            <td class="py-3 px-3">FastAPI Analysis Dispatcher</td>
            <td class="py-3 px-3">In: FastAPI /api/analyze | Out: VAR, Granger, Louvain, Risk</td>
            <td class="py-3 px-3 font-mono text-blue-400">Web Analytics Dashboard</td>
            <td class="py-3 px-3"><span class="px-2 py-0.5 rounded bg-blue-900/50 text-blue-300 border border-blue-700/50 font-mono">MEDIUM</span></td>
          </tr>
          <tr class="hover:bg-[#1c2128] transition">
            <td class="py-3 px-3 font-mono text-indigo-400">v_mcp_bridge</td>
            <td class="py-3 px-3 font-mono text-gray-300">strategify/plugins/mcp_bridge.py</td>
            <td class="py-3 px-3">Epidemiology MCP Server Interface</td>
            <td class="py-3 px-3">In: External LLMs / MCP Clients | Out: CDC, NIH, RxNorm, SEIR Fitter</td>
            <td class="py-3 px-3 font-mono text-blue-400">External Agent Tool Execution</td>
            <td class="py-3 px-3"><span class="px-2 py-0.5 rounded bg-blue-900/50 text-blue-300 border border-blue-700/50 font-mono">MEDIUM</span></td>
          </tr>
          <tr class="hover:bg-[#1c2128] transition">
            <td class="py-3 px-3 font-mono text-teal-400">v_alliance_hypergraph</td>
            <td class="py-3 px-3 font-mono text-gray-300">strategify/hypergraph/alliance.py</td>
            <td class="py-3 px-3">Multilateral Defense Pact Store</td>
            <td class="py-3 px-3">In: Summit, Treaties | Out: Jaccard/Overlap, GEXF</td>
            <td class="py-3 px-3 font-mono text-teal-400">Diplomacy & Gephi Visualization</td>
            <td class="py-3 px-3"><span class="px-2 py-0.5 rounded bg-teal-900/50 text-teal-300 border border-teal-700/50 font-mono">LOW/ISOLATED</span></td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>

  <footer class="text-center text-xs text-gray-500 font-mono">
    Generated by Brain Harness <span class="text-blue-400">data-topology-mapper</span> • 2026-08-31
  </footer>
</body>
</html>
"""

# 3. Repo Reader Brief
repo_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Repo Reader Brief - Strategify Codebase Introspection</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&family=JetBrains+Mono:wght@400;500;600&display=swap" rel="stylesheet">
  <script>
    tailwind.config = {{
      theme: {{
        extend: {{
          fontFamily: {{
            sans: ['Inter', 'sans-serif'],
            mono: ['JetBrains Mono', 'monospace'],
          }}
        }}
      }}
    }};
    mermaid.initialize({{
      startOnLoad: true,
      theme: 'dark',
      themeVariables: {{
        darkMode: true,
        background: '#161b22',
        primaryColor: '#8957e5',
        primaryTextColor: '#f0f6fc',
        primaryBorderColor: '#30363d',
        lineColor: '#58a6ff',
        secondaryColor: '#1f6feb',
        tertiaryColor: '#21262d'
      }}
    }});
  </script>
  <style>
    body {{ background-color: #0d1117; color: #c9d1d9; font-family: 'Inter', sans-serif; }}
    .glass-card {{ background: rgba(22, 27, 34, 0.85); backdrop-filter: blur(12px); border: 1px solid #30363d; }}
  </style>
</head>
<body class="p-6 md:p-10 max-w-7xl mx-auto">
  <!-- Header -->
  <header class="border-b border-[#30363d] pb-6 mb-8 flex flex-col md:flex-row md:items-center md:justify-between gap-4">
    <div>
      <div class="flex items-center gap-3">
        <span class="px-2.5 py-1 text-xs font-mono font-semibold bg-purple-900/60 text-purple-300 border border-purple-700/60 rounded-md">REPO READER</span>
        <span class="text-xs font-mono text-gray-400">Target: D:\GitHub\projects\Strategify</span>
      </div>
      <h1 class="text-3xl font-bold text-white mt-2 tracking-tight">Repository Introspection & 4-Axis Matrix</h1>
      <p class="text-sm text-gray-400 mt-1">Multi-Domain Simulation Architecture, Evolution Trajectory, and Delta Innovation Distillation</p>
    </div>
    <div class="flex items-center gap-3">
      <span class="bg-blue-900/60 text-blue-300 text-xs px-3.5 py-1.5 rounded-full font-mono font-semibold border border-blue-700/60">
        v0.5.0 • 20 Modules • 85+ Test Suites • 80%+ Cov Gate
      </span>
    </div>
  </header>

  <!-- 4-Axis Introspection Matrix Grid -->
  <div class="grid grid-cols-1 md:grid-cols-2 gap-6 mb-8">
    <!-- Axis 1: Architecture & Seams -->
    <div class="glass-card rounded-2xl p-6 shadow-xl border-t-4 border-t-blue-500">
      <div class="flex items-center justify-between mb-3">
        <h2 class="text-base font-bold text-white uppercase tracking-wider">Axis 1: Architecture & Seams</h2>
        <span class="text-xs font-mono text-blue-400 bg-blue-950/60 px-2 py-0.5 rounded">Core IoC & Registry</span>
      </div>
      <ul class="text-xs space-y-2 text-gray-300">
        <li><strong class="text-white">Subsystem Lifecycle:</strong> <code class="text-blue-300">SubsystemRegistry</code> centralizes initialization and deterministic ordered execution across 17 simulation engines (Trade, Supply Chain, Escalation, Coalitions, Diplomacy, Conflict, Health, Temporal, Propaganda, Prolog).</li>
        <li><strong class="text-white">Web & API Decoupling:</strong> <code class="text-blue-300">AnalysisRegistry</code> decouples time-series/causal handlers from FastAPI endpoints, and <code class="text-blue-300">AgentStateAdapter</code> serializes agent properties and GeoJSON FeatureCollections for React-Leaflet live mapping.</li>
        <li><strong class="text-white">Cross-Language Bridges:</strong> <code class="text-blue-300">StrategicBridge</code> interfaces SWI-Prolog for axiomatic fact verification (<code class="text-gray-400">traits.pl</code>), while <code class="text-blue-300">ClojureBridge</code> manages MCTS counterfactual timeline branching.</li>
        <li><strong class="text-white">Dynamic Skill Client:</strong> <code class="text-blue-300">FlywheelSkillClient</code> queries and executes remote FastAPI/MCP skills from Skill Flywheel.</li>
      </ul>
    </div>

    <!-- Axis 2: Trajectories & Evolution -->
    <div class="glass-card rounded-2xl p-6 shadow-xl border-t-4 border-t-emerald-500">
      <div class="flex items-center justify-between mb-3">
        <h2 class="text-base font-bold text-white uppercase tracking-wider">Axis 2: Trajectories & Evolution</h2>
        <span class="text-xs font-mono text-emerald-400 bg-emerald-950/60 px-2 py-0.5 rounded">Commit Trajectory</span>
      </div>
      <ul class="text-xs space-y-2 text-gray-300">
        <li><strong class="text-white">Phase 23 Architecture Refactor (<code class="text-emerald-300">927b2de</code>):</strong> Extracted SubsystemRegistry, AnalysisRegistry, and AgentStateAdapter to eliminate god-object coupling in GeopolModel.</li>
        <li><strong class="text-white">Mesa 3 Compatibility Layer (<code class="text-emerald-300">0a4a92d</code>):</strong> Introduced RandomActivation and TextElement shims with optional dependency fallbacks for forward-compatibility.</li>
        <li><strong class="text-white">Hypergraph Alliances & Swarm Deliberation (<code class="text-emerald-300">8fd4f9b</code>, <code class="text-emerald-300">1817e1b</code>):</strong> Integrated Em-Cubed N-ary hyperedges for multi-state treaties and Borda count payoff voting for LLM agent swarms.</li>
        <li><strong class="text-white">Live Supply Chain & React-Leaflet Map (<code class="text-emerald-300">295657a</code>):</strong> Implemented multi-commodity directed trade graphs, betweenness centrality chokepoints, and full-stack GeoJSON rendering.</li>
      </ul>
    </div>

    <!-- Axis 3: Verification & Standards -->
    <div class="glass-card rounded-2xl p-6 shadow-xl border-t-4 border-t-amber-500">
      <div class="flex items-center justify-between mb-3">
        <h2 class="text-base font-bold text-white uppercase tracking-wider">Axis 3: Verification Gates</h2>
        <span class="text-xs font-mono text-amber-400 bg-amber-950/60 px-2 py-0.5 rounded">Quality Invariants</span>
      </div>
      <ul class="text-xs space-y-2 text-gray-300">
        <li><strong class="text-white">85+ Test Suites:</strong> Comprehensive unit, integration, and scenario tests with <code class="text-amber-300">--cov-fail-under=80</code> and 20s execution timeouts.</li>
        <li><strong class="text-white">Deterministic Game-Theoretic Invariants:</strong> GeopolModel seeds <code class="text-gray-400">random</code> with 42, and Nash equilibrium tie-breaking strictly selects index 0 from <code class="text-gray-400">support_enumeration()</code>.</li>
        <li><strong class="text-white">Static Verification Regimes:</strong> Ruff linting (<code class="text-gray-400">E, F, W, I, UP, B, C4, SIM, RSE, TRY, PL, PERF, N</code>), Mypy strict type hints, and Bandit security scans.</li>
      </ul>
    </div>

    <!-- Axis 4: Delta Innovations -->
    <div class="glass-card rounded-2xl p-6 shadow-xl border-t-4 border-t-purple-500">
      <div class="flex items-center justify-between mb-3">
        <h2 class="text-base font-bold text-white uppercase tracking-wider">Axis 4: Delta Innovations</h2>
        <span class="text-xs font-mono text-purple-400 bg-purple-950/60 px-2 py-0.5 rounded">Novel Modeling Assets</span>
      </div>
      <ul class="text-xs space-y-2 text-gray-300">
        <li><strong class="text-white">Supply Chain Chokepoint & Shock Engine:</strong> Betweenness centrality scoring across strategic maritime bottlenecks (Bosphorus, Hormuz, Malacca, Suez) with dynamic economic capability penalty propagation.</li>
        <li><strong class="text-white">Multilateral Hypergraph Alliance Tracker:</strong> High-order N-ary hyperedges tracking defense pacts with Jaccard portfolio overlap calculations and GEXF export.</li>
        <li><strong class="text-white">Multi-Persona Swarm with Game-Theoretic Voting:</strong> 4 domain ministers deliberating across Ollama/OpenAI/Anthropic APIs or heuristics with Majority, Borda count, and Unanimous voting rules.</li>
        <li><strong class="text-white">Epidemiology MCP Bridge & ODE Fitter:</strong> Stateless MCP server (spec <code class="text-purple-300">2026-07-28</code>) exposing CDC SODA, NIH RePORTER, RxNorm, and SEIR parameter estimation pipelines.</li>
      </ul>
    </div>
  </div>

  <!-- Mermaid Architectural Topography -->
  <div class="glass-card rounded-2xl p-6 shadow-xl mb-8">
    <h2 class="text-base font-semibold text-white mb-4">Repository Architectural Topography</h2>
    <div class="mermaid">
      graph TD
        subgraph WebAndFrontend["Web, API & Frontend Layer"]
          Vite["React 18 + Vite Frontend (React-Leaflet)"]
          FastAPI["FastAPI Web API (uvicorn)"]
          AgentAdapt["AgentStateAdapter (GeoJSON Collections)"]
          AnalysisReg["AnalysisRegistry (VAR, Granger, Louvain, Risk)"]
        end

        subgraph CoreSim["Core Simulation Engine"]
          Model["GeopolModel (Mesa 2.3.4)"]
          Subsys["SubsystemRegistry (17 Engines)"]
          StateActors["StateActorAgent Network"]
          Influence["InfluenceMap (Moran's I & Contagion)"]
        end

        subgraph ReasoningAndLogic["Reasoning, Swarms & Cross-Language Logic"]
          Swarm["StrategifySwarm (4 Domain Ministers)"]
          Hyper["MultilateralAllianceTracker (HypergraphStore)"]
          Supply["SupplyChainEngine (Chokepoints & Shocks)"]
          Prolog["StrategicBridge (SWI-Prolog traits.pl)"]
          Clojure["ClojureBridge (MCTS Timelines)"]
        end

        subgraph ExternalIntegrations["External Intelligence & Tools"]
          OSINT["FeaturePipeline (GDELT, ACLED, VADER)"]
          MCPBridge["EpidemiologyMCPBridge (CDC, NIH, RxNorm)"]
          Flywheel["FlywheelSkillClient (MCP Server)"]
        end

        Vite <-->|"REST / WebSockets"| FastAPI
        FastAPI --> AgentAdapt
        FastAPI --> AnalysisReg
        AgentAdapt --> Model
        AnalysisReg --> Model

        Model --> Subsys
        Subsys --> StateActors
        Subsys --> Influence
        Subsys --> Supply
        Subsys --> Prolog
        Model --> Swarm
        Model --> Hyper
        Model --> OSINT
        
        Subsys --> Clojure
        Subsys --> Flywheel
        MCPBridge --> OSINT

        classDef web fill:#1f6feb,stroke:#388bfd,color:#fff;
        classDef sim fill:#238636,stroke:#2ea043,color:#fff;
        classDef reason fill:#8957e5,stroke:#a371f7,color:#fff;
        classDef ext fill:#d97706,stroke:#f59e0b,color:#fff;

        class Vite,FastAPI,AgentAdapt,AnalysisReg web;
        class Model,Subsys,StateActors,Influence sim;
        class Swarm,Hyper,Supply,Prolog,Clojure reason;
        class OSINT,MCPBridge,Flywheel ext;
    </div>
  </div>

  <!-- Quantitative Scoring & 3-Tier Adoption Roadmap -->
  <div class="glass-card rounded-2xl p-6 shadow-xl mb-8">
    <div class="flex items-center justify-between mb-4">
      <div>
        <h2 class="text-base font-semibold text-white">Quantitative Prioritization & Adoption Matrix</h2>
        <p class="text-xs text-gray-400">Score Formula: <code class="text-purple-300">Total = Usefulness + (6 - Difficulty) + Value + Fit (Max: 20)</code></p>
      </div>
    </div>

    <div class="overflow-x-auto">
      <table class="w-full text-left text-xs border-collapse">
        <thead>
          <tr class="border-b border-[#30363d] text-gray-400 font-mono">
            <th class="py-2.5 px-3">Candidate Asset / Feature</th>
            <th class="py-2.5 px-3">Usefulness (1-5)</th>
            <th class="py-2.5 px-3">Difficulty (1-5)</th>
            <th class="py-2.5 px-3">Value (1-5)</th>
            <th class="py-2.5 px-3">Arch Fit (1-5)</th>
            <th class="py-2.5 px-3">Total Score</th>
            <th class="py-2.5 px-3">Adoption Tier</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-[#30363d] text-gray-300 font-sans">
          <tr class="hover:bg-[#1c2128]">
            <td class="py-3 px-3 font-semibold text-white">SubsystemRegistry Modular Lifecycle (<code class="text-purple-300">subsystem_registry.py</code>)</td>
            <td class="py-3 px-3 font-mono">5</td>
            <td class="py-3 px-3 font-mono">2</td>
            <td class="py-3 px-3 font-mono">5</td>
            <td class="py-3 px-3 font-mono">5</td>
            <td class="py-3 px-3 font-mono font-bold text-emerald-400">19 / 20</td>
            <td class="py-3 px-3"><span class="px-2 py-0.5 rounded bg-emerald-900/50 text-emerald-300 border border-emerald-700/50 font-mono">Tier 1: Quick Win</span></td>
          </tr>
          <tr class="hover:bg-[#1c2128]">
            <td class="py-3 px-3 font-semibold text-white">Supply Chain Betweenness Chokepoints (<code class="text-purple-300">supply_chain.py</code>)</td>
            <td class="py-3 px-3 font-mono">5</td>
            <td class="py-3 px-3 font-mono">3</td>
            <td class="py-3 px-3 font-mono">5</td>
            <td class="py-3 px-3 font-mono">5</td>
            <td class="py-3 px-3 font-mono font-bold text-emerald-400">18 / 20</td>
            <td class="py-3 px-3"><span class="px-2 py-0.5 rounded bg-emerald-900/50 text-emerald-300 border border-emerald-700/50 font-mono">Tier 1: Quick Win</span></td>
          </tr>
          <tr class="hover:bg-[#1c2128]">
            <td class="py-3 px-3 font-semibold text-white">Multilateral Alliance N-ary Hypergraph (<code class="text-purple-300">hypergraph/alliance.py</code>)</td>
            <td class="py-3 px-3 font-mono">5</td>
            <td class="py-3 px-3 font-mono">2</td>
            <td class="py-3 px-3 font-mono">4</td>
            <td class="py-3 px-3 font-mono">5</td>
            <td class="py-3 px-3 font-mono font-bold text-emerald-400">18 / 20</td>
            <td class="py-3 px-3"><span class="px-2 py-0.5 rounded bg-emerald-900/50 text-emerald-300 border border-emerald-700/50 font-mono">Tier 1: Quick Win</span></td>
          </tr>
          <tr class="hover:bg-[#1c2128]">
            <td class="py-3 px-3 font-semibold text-white">Multi-Persona Swarm with Game-Theoretic Voting (<code class="text-purple-300">reasoning/swarm.py</code>)</td>
            <td class="py-3 px-3 font-mono">5</td>
            <td class="py-3 px-3 font-mono">3</td>
            <td class="py-3 px-3 font-mono">5</td>
            <td class="py-3 px-3 font-mono">4</td>
            <td class="py-3 px-3 font-mono font-bold text-blue-400">17 / 20</td>
            <td class="py-3 px-3"><span class="px-2 py-0.5 rounded bg-blue-900/50 text-blue-300 border border-blue-700/50 font-mono">Tier 2: Strategic</span></td>
          </tr>
          <tr class="hover:bg-[#1c2128]">
            <td class="py-3 px-3 font-semibold text-white">Dual-Language Logic Bridges (Prolog & Clojure MCTS) (<code class="text-purple-300">logic/bridge.py, clj.py</code>)</td>
            <td class="py-3 px-3 font-mono">4</td>
            <td class="py-3 px-3 font-mono">4</td>
            <td class="py-3 px-3 font-mono">4</td>
            <td class="py-3 px-3 font-mono">4</td>
            <td class="py-3 px-3 font-mono font-bold text-gray-400">14 / 20</td>
            <td class="py-3 px-3"><span class="px-2 py-0.5 rounded bg-purple-900/50 text-purple-300 border border-purple-700/50 font-mono">Tier 3: Horizon</span></td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>

  <!-- Strengths vs Friction Areas -->
  <div class="grid grid-cols-1 md:grid-cols-2 gap-6 mb-8">
    <div class="glass-card rounded-2xl p-6 shadow-xl border-l-4 border-l-emerald-500">
      <h3 class="text-base font-bold text-white mb-3">Architectural Strengths</h3>
      <ul class="text-xs space-y-2 text-gray-300">
        <li><span class="text-emerald-400 font-bold">✓</span> <strong class="text-white">Clean Seam Decoupling:</strong> SubsystemRegistry, AnalysisRegistry, and AgentStateAdapter completely isolate simulation physics from presentation.</li>
        <li><span class="text-emerald-400 font-bold">✓</span> <strong class="text-white">High-Fidelity Multi-Domain Synthesis:</strong> Seamless integration of game theory, economic supply chains, hypergraph treaties, and epidemiology ODEs.</li>
        <li><span class="text-emerald-400 font-bold">✓</span> <strong class="text-white">Extensible Agent Swarms:</strong> Persona-driven deliberation with Borda count voting over game-theoretic action profiles.</li>
      </ul>
    </div>
    <div class="glass-card rounded-2xl p-6 shadow-xl border-l-4 border-l-amber-500">
      <h3 class="text-base font-bold text-white mb-3">Friction Areas & Optimization Seams</h3>
      <ul class="text-xs space-y-2 text-gray-300">
        <li><span class="text-amber-400 font-bold">!</span> <strong class="text-white">External Native Runtimes:</strong> SWI-Prolog (<code class="text-gray-400">swipl</code>) and Leiningen (<code class="text-gray-400">lein</code>) depend on OS environment path presence, requiring fallback guards.</li>
        <li><span class="text-amber-400 font-bold">!</span> <strong class="text-white">Mesa 2.3.4 Pinning:</strong> Explicitly pinned to Mesa 2.3.4 due to breaking agent scheduling API changes in Mesa 3.</li>
      </ul>
    </div>
  </div>

  <footer class="text-center text-xs text-gray-500 font-mono">
    Generated by Brain Harness <span class="text-purple-400">repo-reader</span> • 2026-08-31
  </footer>
</body>
</html>
"""

f1 = temp_dir / f"compute-assessor-{timestamp}.html"
f2 = temp_dir / f"data-topology-review-{timestamp}.html"
f3 = temp_dir / f"repo-reader-{timestamp}.html"

f1.write_text(compute_html, encoding="utf-8")
f2.write_text(topology_html, encoding="utf-8")
f3.write_text(repo_html, encoding="utf-8")

print(f"Generated:")
print(f"1. {f1}")
print(f"2. {f2}")
print(f"3. {f3}")
