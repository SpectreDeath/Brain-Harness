# Hub in-place connection correction — 2026-12-17 EST

## The design intent

The portal hub exists to connect data, tools, and intelligence through
the harnesses: data lives where it lives (local folders, synced cloud
stores, databases, case stores), edited in place under custody, and
harnesses connect to it through the hub — reference, never copy.

## What the wiring actually does today

- Portal ingestion is read-only and can address any local path, but
  directory sources return metadata only (path, size, hash prefix), not
  content. Manifest local_sources resolve relative to the manifest
  directory. The hub connects, but does not deliver content in place to
  downstream steps.
- Recipe steps that need real data bypass the hub: e.g. OSInt run-case
  reads captures from its own manifest directory and refuses any path
  escaping it (unsafe_path). Running the loop on a real case therefore
  requires copying captures out of the canonical store — forking the
  evidence the in-place case manager exists to keep singular.
- The case manager already has the right model: mounted external
  sources, per-source read_only/read_write guards, in-place references,
  hash-chained custody. The composition layer does not use it.

Net: the hub is a connector in name, but the loop still moves copies.
That is not what it is supposed to do.

## Correction

1. **Declared external roots in the hub.** A portal manifest (or hub
   registry) declares named roots: local path or synced-store path,
   read_only by default, bounded (max files/bytes), credential-scrubbed.
   Roots are the only way steps address external data.
2. **Content delivery in place.** Directory/file sources under a declared
   root return content records (text/JSON/CSV as today for single
   files), each record carrying source root, relative path, and sha256
   of the exact bytes read — provenance without copying.
3. **Steps consume hub references, not paths.** run-case and peers accept
   a hub reference (root + case id) or records/1 from the hub step;
   unsafe_path remains for undeclared paths. No step reads outside a
   declared root; no step writes to a read_only root, ever.
4. **Case store as a root type.** A case-manager source mounts as a hub
   root; case-record entities, captures, and hypotheses flow as records
   + triples (see real-data loop gaps plan, gap 1). Edits stay in the
   case manager, in place, hash-chained; the loop reads the canonical
   record where it sits.
5. **Receipts cite roots + hashes.** A run receipt names the roots and
   content hashes it read, so a result is reproducible against the
   in-place store and a changed source is detectable, not silently
   forked.

## Done when

- The investigative loop runs on a real case with zero copied evidence:
  captures referenced in place under a declared read-only root.
- Receipt lists root + per-source hashes; re-run after an in-place edit
  shows the hash change.
- Undeclared-path access still fails closed (unsafe_path preserved).
- Fixture recipes and root suite stay green; dock write_path remains
  false fleet-wide.

## Non-goals

- No write path through the hub in this correction. In-place editing
  stays with the owning tool (case manager) under its own guards; the
  hub connects intelligence to data, it does not become the editor.
- No new third-party dependencies; manifest data parsed, never executed.
