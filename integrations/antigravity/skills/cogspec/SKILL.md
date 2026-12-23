---
name: cogspec
description: >-
  Query CogSpec v2.2 SQLite auto-index, L2 SessionMemoryArena, and .cgx/.cog cartridges
  with batched cog.lookup/cog.explore, route workspaces with cog.route, walk GRAPH_CSR
  dependencies, inspect CogFrame192 line scopes, and commit verified transactions.
---

# CogSpec v2.2 Workflow

Use the `cogspec` MCP server (`cog-mcp`, 9 tools) before reading large specs or full headers:

0. **Catalog -> Batched Fetch:** On Turn 0, `PreInvocation` injects `[CogSpec RegisterFile]`, `U`-ring `SessionMemoryArena` constraints, a compact `[CogSpec Catalog]`, and exact identifier hits inside `<COG_DATA_FENCE>`. On Turn 1, batch all needed docs, symbols, and line spans into one `cog.lookup` or `cog.explore` call.
1. **`cog.lookup(root_path?, query?, queries?, symbols?, spans?, cartridge_dirs?, pvs_tags?, include_index?, max_hits?)`** — Batched lookup across `.cgx`/`.cog` cartridges (`U`), SQLite `auto_index` (`T`), and `CogFrame192` line scopes.
2. **`cog.explore(symbol_or_path, root_path?, focus_line?, hop_limit?, include_cartridges?)`** — One-shot explorer combining `GRAPH_CSR` call chain, `CogFrame192` span, cartridge facts, and L2 memory hits.
3. **`cog.memory(action, root_path?, key?, value?, trust_ring?, snap_id?, max_bytes?)`** — Bounded L2 `SessionMemoryArena` (`U > T > A` trust lattice, LRU eviction, CRC32 `snapshot`/`rollback`).
4. **`cog.route(workspace?, pin?, clear?, conversation_id?)`** — Inspect, switch, pin, or clear the active routed workspace (auto-routing also switches on tool paths/commands and unambiguous prompt cues when configured via `routing_rules.json`).
5. **`cog.index_workspace(root_path?, incremental?, scip_json_path?)`** — Incrementally index source, `.ini`, and `.uasset` files into 3-table `GRAPH_CSR`.
6. **`cog.walk_chain(symbol_or_path, hop_limit?, direction?, root_path?)`** — Walk upstream/downstream dependencies including `.uasset` imports and `[CoreRedirects]`.
7. **`cog.inspect_span(file_path, focus_line?, root_path?)`** — Inspect a single line with `CogFrame192` registers, LOD-1 skeleton, and `±16` verbatim window.
8. **`cog.apply_verified_tx(root_path?, patches, verify_target?, prompt_args?)`** — Stage edits off-disk, enforce redirect closure and `OracleGate`, and commit atomically.
9. **`cog.sleep_crystallize(workspace_path, target_cartridge)`** — Run 4-Gate Anti-Sludge Sleep v2 compilation from verified transaction traces.
