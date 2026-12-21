---
name: cogspec
description: >-
  Query CogSpec SQLite auto-index and .cgx/.cog cartridges with batched cog.lookup,
  walk GRAPH_CSR dependencies, inspect CogFrame192 line scopes, and commit verified transactions.
---

# CogSpec v2.1 Workflow

Use the `cogspec` MCP server (`cog-mcp`) before reading large specs or full headers:

0. **Catalog -> Batched Fetch:** On Turn 0, `PreInvocation` injects `[CogSpec RegisterFile]` (if `.cog/registers.json` exists), a compact `[CogSpec Catalog]` (cartridge counts/PVS tags + SQLite `auto_index` counts), and exact identifier hits inside `<COG_DATA_FENCE>`. On Turn 1, batch all needed docs, symbols, and line spans into one `cog.lookup` call.
1. **`cog.lookup(root_path?, query?, queries?, symbols?, spans?, cartridge_dirs?, pvs_tags?, include_index?, max_hits?)`** — Batched lookup across `.cgx`/`.cog` cartridges, the stdlib SQLite `auto_index` (C++/C headers, Python/script files, Markdown `##`/`###` sections, and optional Blueprint rows), and `CogFrame192` line scopes.
2. **`cog.index_workspace(root_path, incremental?)`** — Incrementally index source, `.ini`, and `.uasset` files into 3-table `GRAPH_CSR`.
3. **`cog.walk_chain(symbol_or_path, hop_limit?, direction?, root_path?)`** — Walk upstream/downstream dependencies including `.uasset` imports and `[CoreRedirects]`.
4. **`cog.inspect_span(file_path, focus_line?, root_path?)`** — Inspect a single line with `CogFrame192` registers, LOD-1 skeleton, and `±16` verbatim window.
5. **`cog.apply_verified_tx(root_path?, patches, verify_target?, prompt_args?)`** — Stage edits off-disk, enforce redirect closure and `OracleGate`, and commit atomically.
6. **`cog.sleep_crystallize(workspace_path, target_cartridge)`** — Run 4-Gate Anti-Sludge Sleep v2 compilation from verified transaction traces.
