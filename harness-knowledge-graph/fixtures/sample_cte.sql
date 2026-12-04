WITH RECURSIVE walk(root, node, depth, path) AS (
  SELECT src AS root, dst AS node, 1 AS depth, '|' || src || '|' || dst || '|' AS path
  FROM kg_edges
  WHERE src = ?
  UNION ALL
  SELECT w.root, e.dst, w.depth + 1, w.path || e.dst || '|'
  FROM walk w
  JOIN kg_edges e ON e.src = w.node
  WHERE instr(w.path, '|' || e.dst || '|') = 0
    AND w.depth < 6
)
SELECT root, node, depth, path FROM walk LIMIT 100;
