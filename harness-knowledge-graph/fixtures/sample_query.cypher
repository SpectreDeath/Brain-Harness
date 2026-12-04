MATCH (s:Entity)-[r:EVIDENCE_REL*1..4]->(o:Entity)
WHERE s.id = $start_id
RETURN s.id AS src, o.id AS dst, length(r) AS hops
LIMIT 100;
