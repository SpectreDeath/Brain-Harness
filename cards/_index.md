# Spawned Harnesses Landscape Cards Index

Links: [Landscape Graph JSON](landscape_graph.json) | [Dialog Facts](landscape.dialog) | [Cypher](landscape_graph.cypher) | [Snap Memory](snap_memory.json)

| Harness | Domain | Consumes | Produces | Primary Snap Targets |
|---|---|---|---|---|
| [harness-cloud-k8s](harness-cloud-k8s.md) | `infra_and_cloud` | `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1`, `sarif/2.1.0` | `harness-security-forensics`, `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-knowledge-graph](harness-knowledge-graph.md) | `data_engineering` | `kg_triples/1`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-ontology-spider` |
| [harness-security-forensics](harness-security-forensics.md) | `security_and_forensics` | `sarif/2.1.0`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1`, `sarif/2.1.0` | `harness-knowledge-graph`, `harness-ontology-spider` |
