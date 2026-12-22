# Spawned Harnesses Landscape Cards Index

Links: [Landscape Graph JSON](landscape_graph.json) | [Dialog Facts](landscape.dialog) | [Cypher](landscape_graph.cypher) | [Snap Memory](snap_memory.json)

| Harness | Domain | Consumes | Produces | Primary Snap Targets |
|---|---|---|---|---|
| [harness-data-lakehouse](harness-data-lakehouse.md) | `data_engineering` | `records/1`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-data-viz](harness-data-viz.md) | `data_analysis_and_visualization` | `records/1`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-knowledge-graph](harness-knowledge-graph.md) | `data_engineering` | `kg_triples/1`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-ontology-spider` |
| [harness-memory-graph](harness-memory-graph.md) | `memory_and_epistemics` | `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-mind-artifact-miner](harness-mind-artifact-miner.md) | `memory_and_epistemics` | `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-ontology-spider](harness-ontology-spider.md) | `ontology_reasoning` | `kg_triples/1`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1`, `action_proposal/1` | `harness-knowledge-graph`, `harness-portal-hub` |
| [harness-portal-hub](harness-portal-hub.md) | `portal_and_connectors` | `action_proposal/1`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1`, `records/1` | `harness-knowledge-graph`, `harness-ontology-spider`, `harness-stylometry-forensics`, `harness-data-viz` |
| [harness-repo-distiller](harness-repo-distiller.md) | `knowledge_distillation` | `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-self-evolution](harness-self-evolution.md) | `agent_orchestration` | `eval_report/1`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
