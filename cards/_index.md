# Spawned Harnesses Landscape Cards Index

Links: [Landscape Graph JSON](landscape_graph.json) | [Dialog Facts](landscape.dialog) | [Cypher](landscape_graph.cypher) | [Snap Memory](snap_memory.json)

| Harness | Domain | Consumes | Produces | Primary Snap Targets |
|---|---|---|---|---|
| [harness-electronics-lab](harness-electronics-lab.md) | `electronics_engineering` | `json/any` | `pipeline_report/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-knowledge-graph](harness-knowledge-graph.md) | `data_engineering` | `kg_triples/1`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-ontology-spider` |
| [harness-ontology-spider](harness-ontology-spider.md) | `ontology_reasoning` | `kg_triples/1`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1`, `action_proposal/1` | `harness-knowledge-graph`, `harness-portal-hub` |
