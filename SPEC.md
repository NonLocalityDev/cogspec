# CogSpec v2.0 — Four-Pillar CPU-Native Modular Intelligence (`.cgx` / `.cgx.pack`)

- **Spec Identifier:** `cogspec/2.0` (`cog-mcp/1.0`, `MCP-Protocol-Version: 2026-07-28`)
- **Binary Magic:** `CGXPACK2` (backward compatible with `CGXPACK1`; `16 KiB` / `0x4000` page aligned)
- **License:** MIT
- **Reference Benchmark:** `LoadoutBench` (`0-GPU` CPU+RAM+SSD Systems Evaluation)

---

## 1. The Four Lean Pillars

`CogSpec v2.0` strips away ornamental complexity (no `PlatonicKey256` hidden-state extraction, no `DIFFLOGIC_L1` gate arrays, no parabolic `i128` hulls, no heavy external DBs) and standardizes four orthogonal CPU-native systems pillars:

1. **Exact Memory (`CGXPACK2` + `GRAPH_CSR` + Read-Only `LENSES`):**
   - `16 KiB`-aligned binary packs supporting both zero-copy `mmap` and unbuffered `FILE_FLAG_NO_BUFFERING` (`direct_io`) for `PAK_DATA` while pinning `PAK_INDEX` in RAM.
   - 3-table incremental dependency graph (`Defines`, `References`, `Transforms`) with 64-bit PVS subsystem bitmasks, optional SCIP JSON ingest (`qualified_id` disambiguation), and Dark-Edge detection.
   - Zero-import, read-only `.uasset` perimeter lens (`0x9E2A83C1` magic + `NameMap`/`ImportMap` extraction) gated by `< 5 ms` execution, `0` bytes mutated, and `>= 95%` symbol resolution closure against `.h` `Defines`.
2. **Hard Verification (`tx_staging` ACID `ActionBus` + `OracleGate`):**
   - Off-disk Copy-on-Write multi-file span staging (preserving CRLF/LF and untouched formatting), Ring-0 Protected Sink denylist, and atomic temp-file + `os.replace` commit.
   - **Hop-0 Wave Termination:** `.cpp` body edits with unchanged `.h` `interface_hash` flag `0` downstream callers.
   - **Mandatory Redirect Closure:** renaming reflected `.h` symbols with `opaque_asset_refs > 0` blocks commit unless a matching `[CoreRedirects]` `Transforms` entry is staged in the same transaction.
   - **Toolchain-Epoch Witness Replay:** `oracle_epoch_crc` tracks compiler/API epochs and auto-quarantines invalidated rules on epoch changes.
3. **Post-Discovery Compression (`sleep_v2` 4-Gate Anti-Sludge Compiler):**
   - **Gate 1:** `$ARG` prompt-literal lifting + `Draft_Failed -> Draft_Verified` slicing; rejects zero-entropy one-off renames/constants at `0` stored bytes while retaining multi-file `[CoreRedirects]` schemas.
   - **Gate 2 & 3:** `K >= 2` nursery promotion into `0`-token `invariants.jsonl` or parameterized `templates.jsonl` iff Two-Part MDL (`bits_packed < bits_wake_saved`) passes with `0` false positives + **Subsumption GC** (deleting subsumed narrower rules).
   - **Gate 4:** Counterexample scope-register refinement using `CogFrame192` bi-valued symbolic enums.
4. **Neural Debugging & Transparency (`CogFrame192` + `cog-mcp/1.0`):**
   - `192`-byte (`3 × 64 B` cache lines) split-ring frame (**L1**) with CRC32 integrity, `U > T > A` trust lattice, and mandatory bi-valued symbolic enum projection (`editoronly_data_scope`, `editor_scope`, `opaque_asset_impact`, `redirect_contract_status`).
   - Bounded **L2** `SessionMemoryArena` (`32 KiB–4 MiB`, default `128 KiB`) enforcing `U > T > A` non-overwrite, trust-ordered LRU eviction (never evicting `U`), injection blocking, and CRC32 snapshot/rollback alongside **L3** `CGXPACK2` `direct_io` packs.
   - Deterministic `FrameProfile` replay (`replay_frame`) and stateless-request JSON-RPC 2.0 `stdio` MCP server (`cog.index_workspace`, `cog.walk_chain`, `cog.inspect_span`, `cog.apply_verified_tx`, `cog.sleep_crystallize`, `cog.lookup`, `cog.explore`, `cog.memory`).

---

## 2. `CogFrame192` Binary Layout (`192 Bytes` = `3 × 64 B` Cache Lines)

| Offset | Size | Ring / Section | Fields |
| :--- | :--- | :--- | :--- |
| `0x00..0x3F` | `64 B` | Ring-0 Scope & Dependency | `step_counter`, `file_id`, `line_id`, `brace_depth`, `paren_depth`, `access_mode`, `guard_bitmask`, `guard_stack_depth`, `active_scope_hash`, `inbound_code_refs`, `opaque_asset_refs`, `contract_violation_mask`, `reserved[16]` |
| `0x40..0x8F` | `80 B` | Ring-3 Skill Scratch | `4 × 20 B` isolated per-cartridge banks (`PermissionError` on cross-slot/overflow) |
| `0x90..0x9B` | `12 B` | Trap & Retry Counters | `patch_no_op_count`, `oracle_retry_count`, `trap_mask` (exact `156 B` v1.1 boundary) |
| `0x9C..0xBF` | `36 B` | Provenance & PVS Header | `pvs_mask_u64`, `oracle_epoch_crc`, `tx_generation_id`, `trust_tier`, `winning_pack_layer`, `blast_radius_hop`, `fired_rule_id`, `frame_crc32` |

---

## 3. `CGXPACK2` 7-Lump `16 KiB`-Aligned Archive

1. `MANIFEST` — Cartridge metadata, version, capabilities, budgets
2. `PAK_INDEX` — RAM-pinned `O(1)` symbol -> `(offset, length)` index
3. `PAK_DATA` — Contiguous structured records streamed via `FILE_FLAG_NO_BUFFERING` `direct_io`
4. `GRAPH_CSR` — Serialized 3-table dependency graph (`Defines`, `References`, `Transforms`) + PVS masks
5. `LENSES` — Verified read-only `.uasset` perimeter lens metadata & closure receipts
6. `RULES_WIT` — Deterministic invariants, parameterized templates, and epoch-checked witnesses
7. `ORACLE` — Declarative regex invariants & binary compiler/engine oracle hooks
