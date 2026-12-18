# Hub connection tools — instructions — 2026-12-17 EST

## Principle

The portal hub connects anything: data, tools, agents, devices, storage,
services — so the fleet can reach them through typed ports, in place,
without copies. Its tools are therefore centered on **building
connections**, not describing them.

A connection is real only when real code has made contact: probed the
other side, discovered what it offers, bound it under guards, adapted
its shape to typed ports, and verified a live round-trip. Documentation
about a tool exists only when the tool exists and has been run. No claim
without code; no code without a test that makes contact (fixture server,
temp store, loopback endpoint); no "verified" without a round-trip.

Simple concept, liquid state: anything reachable becomes a bound
connection; bound connections compose into chains and webs; the map of
what is wired to what — physically and digitally — is generated from
the bindings, never hand-drawn.

## What exists today (audit baseline)

14 commands; only fetch-source and query-sqlite make contact. The rest
audit specs, build frames, validate cards, or register names. External
silos are audit-only. Directory sources return metadata, not content.
This plan replaces description-grading with connection-building; audit
survives only as the verify step over a live connection.

## The connection lifecycle (core tools)

Every connection passes through the same lifecycle, whatever the target:

1. **probe** — reachability + protocol identification. Input: a target
   (path, URL, host:port, DB DSN shape, MCP server command/URL, agent
   card, device address). Output: reachable or not, protocol identified,
   latency, auth required or not. Fails closed with a reason, never a
   guess.
2. **discover** — inventory from the live other side: tables/columns,
   buckets/prefixes, MCP tools/resources/prompts, API operations
   (OpenAPI), container services/ports, filesystem shape, device
   capabilities. Output: a schema document with provenance (target,
   timestamp, hash). Discovery from a spec file alone is labeled
   `declared`, never `discovered`.
3. **bind** — create the connection as a named, reusable object:
   target + credential profile (reference, never secret value) +
   read-only by default + bounds (max bytes/rows/time) + allowed
   operations. Bindings persist in the registry; the registry is the
   source of truth for what is wired.
4. **adapt** — shape mapping from discovered schema to typed ports
   (records/1, kg_triples/1, geojson/1, sarif/2.1.0, envelope/1).
   Adapters are generated code or declarative mapping data (parsed,
   never executed as code), each with a test against the live or
   fixture target.
5. **verify** — live round-trip: read through the binding, check shape
   against the adapter, hash exact bytes/records, confirm guards
   (read-only enforced, bounds enforced, credentials scrubbed from
   output). Verification result carries an opinion interval; a
   connection that has never round-tripped is `unverified`, stated
   plainly.
6. **serve** — downstream harnesses and recipes consume the binding by
   reference (connection name), in place. No step receives raw paths or
   credentials; no evidence is copied to be used.
7. **health** — liveness, schema-drift detection (discovered schema
   hash changed since bind), credential expiry, reconnect. Drift marks
   the binding `stale` until re-discovered and re-verified.

Manage tools around the lifecycle: `connections list/show/remove`,
`connections test <name>`, `connections export/import` (bindings as
data, secrets never included).

## Connector families (real code, each with skill + docs + tests)

Each family implements probe/discover/bind/adapt/verify/serve/health
for its target kind. A family is done when a fixture or loopback target
round-trips in tests and the docs show a real run.

- **Local storage** — files, directories (content, not metadata),
  SQLite, DuckDB/CSV/TSV/JSONL/Parquet-shaped tabular files, watched
  folders. Declared roots, read-only guards, content hashes.
- **Networked storage** — SMB/NFS/WebDAV/SFTP mounts and endpoints,
  NAS devices; same root model over the network, latency/bounds aware.
- **Cloud storage** — S3-compatible, GCS, Azure Blob, synced-drive
  folders (Drive/Dropbox/OneDrive local sync roots and APIs where
  available). Bucket/prefix discovery, object streaming with bounds.
- **Databases** — Postgres, MySQL, SQLite first; read-only role
  enforcement, schema discovery, parameterized query tool (no string
  interpolation), row bounds.
- **APIs** — REST/OpenAPI scaffolding: discover operations from a live
  spec, generate a typed client skill (code) with auth profile binding,
  pagination, rate-limit respect; GraphQL introspection where offered.
  Generated clients are real code in the harness, tested against a
  fixture server.
- **MCP** — scaffolding both directions: connect to MCP servers
  (stdio + HTTP), discover tools/resources, bind as connections;
  generate an MCP server skill wrapping a bound connection so other
  agents can consume it. Session lifecycle, fail-closed on protocol
  errors.
- **Agents (ACP/A2A)** — agent-card discovery, capability negotiation,
  task handoff with sealed envelopes, result verification. Cards are
  discovered live, not only validated as files.
- **Containers** — Docker/Podman: discover containers, images, networks,
  volumes, exposed ports; bind a container service as a connection;
  exec only through the kinetic gate, never by default.
- **Devices** — local/networked devices: printers, cameras, sensors,
  serial/USB, mDNS/SSDP discovery on the LAN; capability inventory,
  read-only telemetry first, actuation only through the kinetic gate.
- **Message/event sources** — webhooks (receive with signature
  verification), queues/streams where stdlib-feasible, file-drop
  inboxes; events become records/1 with provenance.

No new third-party dependencies without approval: stdlib first
(http.client, sqlite3, socket, ssl, ftplib, smtplib-shaped tools);
where a family truly needs a driver, it is an explicit approval item,
isolated behind the connector interface.

## The wiring map

- `connections map` generates the map from the registry + discovery
  documents: nodes are connections, harnesses, devices, stores,
  services; edges are bindings, adapters, recipe steps, physical links
  (host, network, mount) and digital links (protocol, port type).
- Output as kg_triples/1 (so the graph/spider can reason over the
  wiring itself), plus a human view in the dashboard (Snap Studio
  sibling: Connection Map) rendering physical and digital layers.
- The map is derived, never hand-maintained; a binding that fails
  health shows degraded on the map automatically.

## Skills and documentation

- Each connector family ships as a skill: SKILL.md (when to use, how to
  probe/bind/verify, guard rules), real code, tests with fixture or
  loopback targets, and a worked example with real output.
- Hub docs: connection lifecycle guide, binding/registry reference,
  credential-profile rules, guard model (read-only default, bounds,
  scrubbing, kinetic gate for anything that writes or actuates),
  wiring-map guide.
- Documentation claims are checked against code in audit: a documented
  command that does not exist, or exists but makes no contact where
  contact is claimed, fails the audit. Docs are written after the tool
  runs, from its real output.

## Guard rules (non-negotiable)

- Read-only by default; write/actuate only via kinetic gate with human
  approval, per binding, never ambient.
- Credentials by profile reference; secret values never in bindings,
  receipts, logs, or generated code; output scrubbed and scrubbing
  tested against known secret shapes.
- Bounds on every read (bytes, rows, time); fail closed on undeclared
  targets, drifted schemas, expired credentials.
- Receipts cite connection name + content hashes; results reproducible
  against the in-place source.
- CSRF/auth on any dashboard surface that can bind, test, or gate
  connections (see paranoid sweep): loopback is not a trust boundary.

## Build order

1. Lifecycle core + registry + local storage family (content in place,
   declared roots) — replaces copy-forking in recipes.
2. Wiring map from registry (triples + dashboard view).
3. MCP client + server scaffolding; API/OpenAPI scaffolding.
4. Cloud storage + databases.
5. Containers + devices + networked storage.
6. Agents + event sources; health/drift across all families.

Each step done when: real code, fixture/loopback round-trip tests
green, skill + docs written from real output, wiring map shows it,
audit claim-check passes.

## Done when (whole plan)

- The investigative loop runs on a real case through a bound connection
  with zero copied evidence, receipt citing connection + hashes.
- A new target (folder, DB, MCP server, API, container, device) goes
  probe → discover → bind → adapt → verify → serve from the CLI, and
  appears on the wiring map without hand-editing.
- No hub command claims contact it does not make; audit verifies this
  mechanically.
