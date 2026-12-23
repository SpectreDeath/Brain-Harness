# Spawned Harnesses Landscape Cards Index

Links: [Landscape Graph JSON](landscape_graph.json) | [Dialog Facts](landscape.dialog) | [Cypher](landscape_graph.cypher) | [Snap Memory](snap_memory.json)

| Harness | Domain | Consumes | Produces | Primary Snap Targets |
|---|---|---|---|---|
| [harness-agent-reliability](harness-agent-reliability.md) | `agent_orchestration` | `json/any` | `pipeline_report/1`, `bundle/2`, `kg_triples/1`, `eval_report/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-arch-modernizer](harness-arch-modernizer.md) | `architecture` | `json/any` | `pipeline_report/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-cloud-k8s](harness-cloud-k8s.md) | `infra_and_cloud` | `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1`, `sarif/2.1.0` | `harness-security-forensics`, `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-context-economizer](harness-context-economizer.md) | `context_engineering` | `json/any` | `pipeline_report/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-data-lakehouse](harness-data-lakehouse.md) | `data_engineering` | `records/1`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-data-viz](harness-data-viz.md) | `data_analysis_and_visualization` | `records/1`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-docs-architect](harness-docs-architect.md) | `developer_experience` | `json/any` | `pipeline_report/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-electronics-lab](harness-electronics-lab.md) | `electronics_engineering` | `json/any` | `pipeline_report/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-geospatial-gis](harness-geospatial-gis.md) | `geospatial_and_osint` | `geojson/1`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1`, `geojson/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-interface-studio](harness-interface-studio.md) | `interface_engineering` | `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-kernel-plugin-dev](harness-kernel-plugin-dev.md) | `software_engineering` | `json/any` | `pipeline_report/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-knowledge-graph](harness-knowledge-graph.md) | `data_engineering` | `kg_triples/1`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-ontology-spider` |
| [harness-literature-media-forge](harness-literature-media-forge.md) | `knowledge_distillation` | `json/any` | `pipeline_report/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-memory-graph](harness-memory-graph.md) | `memory_and_epistemics` | `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-mind-artifact-miner](harness-mind-artifact-miner.md) | `memory_and_epistemics` | `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-ml-ops](harness-ml-ops.md) | `machine_learning` | `records/1`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-ontology-spider](harness-ontology-spider.md) | `ontology_reasoning` | `kg_triples/1`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1`, `action_proposal/1` | `harness-knowledge-graph`, `harness-portal-hub` |
| [harness-osint](harness-osint.md) | `open_source_intelligence` | `json/any` | `pipeline_report/1`, `bundle/2`, `kg_triples/1`, `geojson/1` | `harness-geospatial-gis`, `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-portal-hub](harness-portal-hub.md) | `portal_and_connectors` | `action_proposal/1`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1`, `records/1`, `mcp_gateway/1` | `harness-knowledge-graph`, `harness-ontology-spider`, `harness-stylometry-forensics`, `harness-data-viz` |
| [harness-repo-distiller](harness-repo-distiller.md) | `knowledge_distillation` | `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-repo-plugin-forge](harness-repo-plugin-forge.md) | `plugin_engineering` | `json/any` | `pipeline_report/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-reverse-engineering](harness-reverse-engineering.md) | `reverse_engineering` | `json/any` | `envelope/1`, `bundle/2`, `kg_triples/1`, `sarif/2.1.0` | `harness-security-forensics`, `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-runtime-governor](harness-runtime-governor.md) | `agent_orchestration` | `json/any` | `pipeline_report/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-security-forensics](harness-security-forensics.md) | `security_and_forensics` | `sarif/2.1.0`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1`, `sarif/2.1.0` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-self-evolution](harness-self-evolution.md) | `agent_orchestration` | `eval_report/1`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-skill-factory](harness-skill-factory.md) | `meta_skills` | `json/any` | `pipeline_report/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-stylometry-forensics](harness-stylometry-forensics.md) | `linguistic_and_stylometric_forensics` | `records/1`, `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-swarm-orchestrator](harness-swarm-orchestrator.md) | `agent_orchestration` | `json/any` | `pipeline_report/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
| [harness-ui-ux](harness-ui-ux.md) | `ui_ux_design_systems` | `json/any` | `pipeline_report/1`, `envelope/1`, `bundle/2`, `kg_triples/1` | `harness-knowledge-graph`, `harness-ontology-spider` |
