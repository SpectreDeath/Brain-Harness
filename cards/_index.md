# Spawned Harnesses Landscape Cards Index

Links: [Landscape Graph JSON](landscape_graph.json) | [Dialog Facts](landscape.dialog) | [Cypher](landscape_graph.cypher) | [Snap Memory](snap_memory.json)

| Harness | Domain | Consumes | Produces | Primary Snap Targets |
|---|---|---|---|---|
| [harness-agent-reliability](harness-agent-reliability.md) | `agent_orchestration` | `json/any` | `pipeline_report/1`, `bundle/2`, `kg_triples/1`, `eval_report/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-context-economizer](harness-context-economizer.md) | `context_engineering` | `json/any` | `pipeline_report/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-knowledge-graph](harness-knowledge-graph.md) | `data_engineering` | `kg_triples/1`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-ontology-spider` |
| [harness-runtime-governor](harness-runtime-governor.md) | `agent_orchestration` | `json/any` | `pipeline_report/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-self-evolution](harness-self-evolution.md) | `agent_orchestration` | `eval_report/1`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-swarm-orchestrator](harness-swarm-orchestrator.md) | `agent_orchestration` | `json/any` | `pipeline_report/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
