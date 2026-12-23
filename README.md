# CogSpec v2.2 & LoadoutBench

[![CogSpec CI](https://github.com/NonLocalityDev/cogspec/actions/workflows/ci.yml/badge.svg)](https://github.com/NonLocalityDev/cogspec/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
![VRAM: 0 MB](https://img.shields.io/badge/GPU%20VRAM-0%20MB%20(0--GPU)-brightgreen)
![Dependencies: Zero](https://img.shields.io/badge/Python%20Deps-0%20(stdlib)-informational)

Coding agents waste tens of thousands of tokens re-reading headers, docs, and specs—and still forget project rules after context compaction. **CogSpec** replaces brute-force context stuffing with a small, deterministic **CPU + RAM + SSD** layer that keeps your project's symbols, scope state, invariants, and verification rules ready at **`0 MB` GPU VRAM** with **zero third-party Python dependencies**.

It is built for real-time apps (Unreal Engine 5, Blender, Godot, Unity, CAD, DCC tools) where the engine already owns the GPU, and works just as well for ordinary C++, Python, Rust, or TypeScript repos.

**What's in the box:**
- **`cog-mcp` (`src/cogspec/mcp_server.py`):** Stateless JSON-RPC 2.0 `stdio` MCP server exposing 9 deterministic tools (`cog.lookup`, `cog.explore`, `cog.memory`, `cog.route`, `cog.index_workspace`, `cog.walk_chain`, `cog.inspect_span`, `cog.apply_verified_tx`, `cog.sleep_crystallize`).
- **`cog-hooks` + `integrations/antigravity/` (`src/cogspec/agy_hooks.py`):** Portable lifecycle hooks (`PreInvocation`, `PreToolUse`, `PostToolUse`, `Stop`) and a drop-in Antigravity plugin template with catalog + `U`-ring L2 memory prefetch, declarative regex guards, auto-checkpointing, and background-build-safe verification reminders.
- **v2.2 Microkernel & `LoadoutBench`:** L1 `192 B` `CogFrame192` frames (`U > T > A` trust lattice) + L2 bounded `SessionMemoryArena` (`32 KiB–4 MiB`, CRC32 snapshots) + L3 `16 KiB`-aligned `CGXPACK2` packs, incremental 3-table `GRAPH_CSR` with optional qualified SCIP JSON ingest, read-only `.uasset` lens, off-disk ACID `tx_staging`, 4-Gate `sleep_v2` rule crystallization, an HTML trace viewer, and native compiler/Blender grading.

---

## Quickstart (2 Minutes, Zero Dependencies)

Requires **Python 3.10+** (standard library only — `pip install -e .` adds zero packages and registers the `cog-mcp`, `cog-hooks`, and `loadoutbench` CLI entrypoints).

```bash
git clone https://github.com/NonLocalityDev/cogspec.git
cd cogspec
pip install -e .
```

### Verify Your Setup

**macOS / Linux (`bash`):**
```bash
CUDA_VISIBLE_DEVICES="" PYTHONPATH=src python -m unittest discover -s tests -v
CUDA_VISIBLE_DEVICES="" PYTHONPATH=src python scripts/verify_v2_end_to_end.py
CUDA_VISIBLE_DEVICES="" PYTHONPATH=src python scripts/generate_20_canaries.py --verify
```

**Windows (`PowerShell`):**
```powershell
$env:CUDA_VISIBLE_DEVICES = ""
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
python scripts/verify_v2_end_to_end.py
python scripts/generate_20_canaries.py --verify
```

The unit suite runs **27 tests** (including `CGXPACK1/2`, `CogFrame192`, `SessionMemoryArena`, `U > T > A` trust lattice, qualified SCIP JSON ingest, `.uasset` lens, ACID `tx_staging`, `sleep_v2`, SQLite `auto_index`, `cog.lookup`, `cog.explore`, `cog.memory`, `agy_hooks`, and IP/path hygiene checks). Native C++ oracle tests automatically use `msvc_cl` on Windows or `clang++`/`g++` on Linux/macOS; Blender tests run against headless Blender 5.x when installed.

### Mount in an MCP Client

Copy [`mcp_config.example.json`](mcp_config.example.json) into your MCP client config:

```json
{
  "mcpServers": {
    "cogspec": {
      "command": "python",
      "args": ["-m", "cogspec.mcp_server"],
      "env": {
        "PYTHONPATH": "${workspaceFolder}/src",
        "CUDA_VISIBLE_DEVICES": ""
      }
    }
  }
}
```

### Install the Portable Antigravity Plugin

From the repo root (after `pip install -e .`):

- **Windows (PowerShell):**
  ```powershell
  Copy-Item -Recurse integrations\antigravity "$env:USERPROFILE\.gemini\config\plugins\cogspec"
  ```
- **macOS / Linux (`bash`):**
  ```bash
  cp -r integrations/antigravity ~/.gemini/config/plugins/cogspec
  ```

Then enable **CogSpec Cognitive Engine** in Antigravity Customizations (Plugins). See [`integrations/antigravity/README.md`](integrations/antigravity/README.md) for optional settings.

---

## How It Works Day-to-Day

Instead of dumping full headers or giant markdown specs into the prompt on every turn, CogSpec uses a tight **Catalog -> Batched Lookup -> Verified Edit** loop:

1. **Turn 0 (`PreInvocation`):**
   - Incrementally syncs the local SQLite `auto_index` (`mtime` diff; DBs live in `~/.cache/cogspec/index/`, never inside your repo).
   - Injects `[CogSpec RegisterFile]` for each active workspace root that has `.cog/registers.json` and `U`-ring `SessionMemoryArena` entries from `.cog/session_arena.json` (deduplicated on an 8-turn TTL / SHA256 hash so user constraints survive compactions).
   - Injects a compact `[CogSpec Catalog]` showing cartridge entry counts, top PVS tags, and `auto_index` symbol counts.
   - Prefetches **only exact symbol/alias hits** from cartridges (no noisy dumps on broad keywords), wrapped inside `<COG_DATA_FENCE trust="data-only">`.
   - Empty or scratch chats with no active workspace are complete no-ops (zero DBs created, nothing injected).
2. **Turn 1 (Batched `cog.lookup` / One-Shot `cog.explore`):** The agent fetches everything it needs—cartridge facts, indexed C++/script/Markdown symbols, `GRAPH_CSR` call chains, L2 `SessionMemoryArena` hits, and `CogFrame192` line scopes—in **one** call:
   ```json
   {
     "root_path": "/path/to/your/app",
     "queries": ["damage pipeline", "save format"],
     "symbols": ["ASampleWeapon", "TObjectPtr"],
     "spans": [{ "file_path": "Source/Game/SampleWeapon.h", "focus_line": 42 }]
   }
   ```
3. **Edit & Verify (`PreToolUse` / `PostToolUse` / `Stop`):**
   - `PreToolUse` checks optional workspace regex rules (`.cog/oracle_rules.json`), clears dirty verification state, and auto-snapshots `.cog/session_arena.json` when an allowed build/test command launches—so slow **async/background builds** never trigger false stop reminders.
   - `PostToolUse` re-indexes any modified file in SQLite immediately and marks source files dirty in repos that contain `.cog/` or `cartridges/` (or when `COGSPEC_FORGETTING_GUARD=1`).
   - `Stop` fires **at most once** if source files were modified without launching a build/test command, reminding the agent to verify before finishing.

### `cog-mcp` Tools Reference (9 Tools)

| Tool | Key Inputs | When to Use |
| :--- | :--- | :--- |
| **`cog.lookup`** | `root_path`, `query`/`queries`, `symbols`, `spans`, `cartridge_dirs`, `pvs_tags`, `include_index`, `max_hits` | Default first stop. Batches `.cgx`/`.cog` cartridge lookup (`U`), SQLite `auto_index` search (`T`), and `CogFrame192` line scopes into one `<COG_DATA_FENCE>` response. |
| **`cog.explore`** | `symbol_or_path`, `root_path`, `focus_line`, `hop_limit`, `include_cartridges` | One-shot explorer combining `walk_chain` + `inspect_span` + cartridge (`U`) & L2 `SessionMemoryArena` hits in a single MCP turn. |
| **`cog.memory`** | `action`, `root_path`, `key`, `value`, `trust_ring`, `snap_id`, `max_bytes` | Manage bounded L2 `SessionMemoryArena` (`32 KiB–4 MiB`) with `U > T > A` non-overwrite, LRU eviction, and CRC32 `snapshot`/`rollback`. |
| **`cog.route`** | `workspace`, `pin`, `clear`, `conversation_id` | Inspect, switch, pin, or clear the active routed workspace for hooks and default MCP calls (auto-routes on tool paths and unambiguous prompt cues via `routing_rules.json`). |
| **`cog.index_workspace`** | `root_path`, `incremental`, `scip_json_path` | Build or refresh the 3-table `GRAPH_CSR` dependency graph (`.h`/`.hpp`/`.cpp`/`.ini`/`.py`/`.uasset`), auto-ingesting optional qualified `Class::Method` SCIP JSON (`.cog/index.scip.json`). |
| **`cog.walk_chain`** | `symbol_or_path`, `hop_limit`, `direction`, `root_path` | Check upstream/downstream blast radius across headers, code, `[CoreRedirects]`, and `.uasset` imports before renaming or changing an interface. |
| **`cog.inspect_span`** | `file_path`, `focus_line`, `root_path` | Pull `CogFrame192` registers (access specifier, `#if` guards, inbound refs), LOD-1 class skeleton, and `±16` verbatim lines around a single target line. |
| **`cog.apply_verified_tx`** | `root_path`, `patches`, `verify_target`, `prompt_args` | Stage multi-file span edits off-disk, enforce redirect closure + Protected Sink sandboxing + `OracleGate`, and commit atomically (`os.replace`). |
| **`cog.sleep_crystallize`** | `workspace_path`, `target_cartridge` | Distill verified `.cogspec_tx_traces.jsonl` fixes through 4-Gate Anti-Sludge Sleep v2 into reusable invariants/templates (rejecting one-off sludge). |

---

## Extending CogSpec for Your Own Application

You can adopt CogSpec incrementally across four levels—starting with zero code and only writing Python if you need a new language parser, binary asset lens, or compiler oracle.

### Level 1 — Zero-Code Workspace Setup (Any Repo or Language)

Add a `.cog/` folder in your project root (or a custom Markdown docs folder):

1. **Pin active context across compactions (`.cog/registers.json`):**
   Any scalar key-value pairs (`str`, `int`, `float`, `bool`) are injected by `PreInvocation` whenever they change or expire (8-turn TTL). Multi-root workspaces emit one line per repo (`[CogSpec RegisterFile:<repo>]`). Set `docs_dir` (or `sanitized_docs_dir`) to index Markdown outside `docs/`/`Docs/`:
   ```json
   {
     "active_baseline": "v2.4-release",
     "target_platform": "win64-dx12",
     "docs_dir": "Documentation/Specs",
     "current_focus": "Physics determinism and save migration"
   }
   ```
2. **Add declarative guardrail rules (`.cog/oracle_rules.json`):**
   A JSON array checked by `PreToolUse` on every `write_file` / `edit_file` (implemented in `_check_declarative_oracle` in `src/cogspec/agy_hooks.py`). Use it to block retired APIs, unsafe patterns, or forbidden imports before they hit disk:
   ```json
   [
     {
       "pattern": "\\bLegacyPhysicsVolume\\b",
       "path_pattern": "\\.(h|hpp|cpp)$",
       "message": "Use PhysicsRegion instead of retired LegacyPhysicsVolume."
     },
     {
       "pattern": "\\bprint\\(",
       "path_pattern": "^src/",
       "message": "Use the structured logger instead of print() in src/."
     }
   ]
   ```
3. **Structure docs for automatic section indexing:**
   Put architecture notes and behavior specs under `docs/` or `Docs/` (or your `docs_dir`) using `##` and `###` headings. `auto_index` splits each section with exact `L<start>-L<end>` line ranges so agents read only the section they need.
4. **Match your build/test commands:**
   By default `[CogSpec ForgettingGuard]` clears dirty state on `pytest`, `unittest`, `cargo test`, `go test`, `npm test`, `cmake --build`, `msbuild`, `Build.bat`, `build_*.ps1`, `UnrealEditor*.exe`, and `verify_v2_end_to_end`. Override it with `COGSPEC_VERIFY_CMD_REGEX`, and set `COGSPEC_FORGETTING_GUARD=1` to enable reminders in repos without `.cog/` or `cartridges/`.

---

### Level 2 — Author a Domain Cartridge (`.cgx` / `.cog`, Zero Python)

Package durable rules, API migrations, and verification regexes into a shareable directory. `cog.lookup` and `cog-hooks` auto-discover `.cgx` and `.cog` folders placed under `<workspace>/cartridges/`, `<workspace>/.cog/`, or `<workspace>/bundles/` (or passed explicitly via `cartridge_dirs`).

Layout (matching [`cartridges/ue5-cpp-hygiene.cgx/`](cartridges/ue5-cpp-hygiene.cgx/)):

```text
cartridges/my-app-rules.cgx/
├── manifest.json            # id, version, kind, capability allowlist, budgets
├── knowledge/
│   └── entries.jsonl        # 1 JSON object per line (keep typed_value <= 400 tokens)
├── behavior/                # optional (used by tx_staging & sleep_v2)
│   ├── contract.json        # deterministic/fuzzy slots & allowed opcodes
│   └── rules.jsonl          # exact/template rewrite rules
└── verify/                  # optional
    └── oracle.json          # regex_required / regex_forbidden checks
```

Example `knowledge/entries.jsonl` line:
```json
{"entry_id": "app_e01", "symbol": "SaveHeaderV2", "aliases": ["save_schema", "SaveV2"], "category": "persistence", "typed_value": "Save files must write SaveHeaderV2 with magic 0x53415632 and CRC32 before chunk payloads. See src/save/header.h.", "pvs_tags": ["cpp", "save", "format"]}
```

Tips:
- **Keep entries short and grounded:** Aim for ≤ 400 tokens per entry and cite real repo paths (`src/...`, `Source/...`, `docs/...`).
- **Reality-check your cartridge:** Call `cogspec.auto_index.audit_cartridge_reality(cartridge_dir, [repo_root])` to catch oversized entries, missing cited paths, or optional manifest `layers` SHA256 mismatches.
- **Compile for `direct_io` / `mmap` (optional):** Call `cogspec.cgx_pack.pack_cgx_v2(cartridge_dir, out_pack_path)` to compile the directory into a `16 KiB`-aligned `CGXPACK2` binary pack.

---

### Level 3 — Index External or Binary Assets (`upsert_blueprints`)

Engines and DCC tools store crucial structure inside binary or editor-owned assets (Unreal Blueprints/DataAssets, Unity prefabs/ScriptableObjects, Godot `.tscn`/`.tres`, Blender node trees, CAD assemblies). Instead of pulling binary files into context or running a heavy editor scan on every prompt, push lightweight rows directly into CogSpec's local SQLite index from an editor script or export step:

```python
from pathlib import Path
from cogspec.auto_index import upsert_blueprints

upsert_blueprints(
    Path("/path/to/your/app"),
    [
        {
            "symbol": "BP_PlayerInventory",
            "asset_path": "/Game/Systems/BP_PlayerInventory",
            "kind": "bp",  # one of: bp | wbp | abp | da
            "summary": "bp BP_PlayerInventory : UInventoryComponent",
            "detail": "parent=UInventoryComponent; props=MaxSlots,WeightCap",
            "tags": ["bp", "inventory", "ui"],
        }
    ],
)
```

`sync_workspace_index()` preserves all `bp`/`wbp`/`abp`/`da` rows across file syncs, and **shallow re-dumps (`detail=""`) never overwrite existing non-empty `detail`**. Once inserted, assets are immediately searchable via `cog.lookup(symbols=["BP_PlayerInventory"])`.

---

### Level 4 — Add a New Language, Dependency Lens, or Compiler Oracle

When you want deeper structural support in `src/cogspec/`:

1. **New language in SQLite `auto_index` (`src/cogspec/auto_index.py`):**
   - Currently indexes `.h`/`.hpp` (`cpp`), `.py`/`.gd`/`.luau`/`.slang`/`.gdshader` (`script`), and Markdown under doc roots (`md_section`).
   - Add your extension (e.g. `.rs`, `.ts`, `.cs`, `.go`) to `_classify_kind()`, dispatch a parser in `_parse_file()` returning `(symbol, symbol_lower, kind, rel_path, line_no, tags, summary)` tuples, and ensure it is listed in `_SOURCE_SUFFIXES` in `src/cogspec/agy_hooks.py` if you want `[CogSpec ForgettingGuard]` to track edits.
2. **New dependency extractor or read-only binary lens (`src/cogspec/graph_csr.py`):**
   - Populate the three `GRAPH_CSR` tables (`Defines`, `References`, `Transforms`) for your project's import/include syntax or config redirect format.
   - For binary asset formats, follow the read-only perimeter lens contract established by `inspect_uasset_readonly()`: parse headers/tables directly in Python with zero mutation (`mutated_bytes == 0`), target `< 5 ms` per asset, and measure symbol resolution closure against source `Defines`.
3. **New compiler or runtime oracle (`src/cogspec/oracle_gate.py`):**
   - Return an `OracleVerdict(passed, reasons, compiler_exit_code, compiler_stderr, backend)` mirroring `run_clang_syntax_oracle()` or `run_headless_blender_oracle()`.
   - Keep capability boundaries tight: `verify_path_capability()` blocks writes to `PROTECTED_SINKS` (`*.Build.cs`, `CMakeLists.txt`, `Makefile`, `*.uproject`, `package.json`, `pyproject.toml`, `.git/*`, `.agents/*`, etc.) before touching disk.

### Environment Variables

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `COGSPEC_INDEX_DIR` | `~/.cache/cogspec/index` | Directory where per-workspace SQLite `auto_index` databases are stored. |
| `COGSPEC_ROUTING_RULES` | `~/.cache/cogspec/routing_rules.json` | Optional JSON mapping workspaces, aliases, prompt/command patterns, and `extra_cartridge_dirs`. |
| `COGSPEC_ACTIVE_ROUTE` | `~/.cache/cogspec/active_route.json` | Pointer file tracking the active routed/pinned workspace across hooks and default MCP calls. |
| `COGSPEC_VERIFY_CMD_REGEX` | Built-in build/test list | Case-insensitive regex matching commands that clear `[CogSpec ForgettingGuard]` dirty state. |
| `COGSPEC_FORGETTING_GUARD` | unset | Set to `1` to enforce the `Stop` verification reminder even without `.cog/` or `cartridges/`. |
| `CUDA_VISIBLE_DEVICES` | `""` (set by `cog-mcp`) | Keeps CogSpec strictly on CPU at `0 MB` GPU VRAM. |
| `CLANG_BIN` / `MSVC_CL_BIN` | auto-detected | Override C++ compiler path for `OracleGate`. |
| `BLENDER_BIN` | auto-detected | Override headless Blender 5.x binary path for Python/Blender oracles. |

---

## Four-Pillar Architecture

See the full normative specification in **[SPEC.md](SPEC.md)**.

```mermaid
flowchart LR
    P1["Pillar 1: Exact Memory (CGXPACK2 direct_io + GRAPH_CSR + Read-Only .uasset Lens)"] --> P2["Pillar 2: Hard Verification (Off-Disk ACID tx_staging + CoreRedirects + OracleGate)"]
    P2 --> P3["Pillar 3: Post-Discovery Compression (sleep_v2 4-Gate MDL + Subsumption GC)"]
    P3 --> P4["Pillar 4: Transparency (CogFrame192 192B State + FrameInspector + cog-mcp 2026-07-28)"]
    P4 --> P1
```

1. **Exact Memory (`cgx_pack.py`, `graph_csr.py`, `auto_index.py`):** `16 KiB`-aligned `CGXPACK2` 7-lump containers (backward compatible with `CGXPACK1`) using RAM-pinned `PAK_INDEX` + unbuffered `FILE_FLAG_NO_BUFFERING` / `O_DIRECT` (`direct_io`) `PAK_DATA` streaming, a 3-table incremental dependency graph (`Defines`, `References`, `Transforms`), Dark-Edge detection, a zero-import read-only `.uasset` (`0x9E2A83C1`) perimeter lens, and a pure-stdlib SQLite `auto_index`.
2. **Hard Verification (`tx_staging.py`, `oracle_gate.py`):** Off-disk Copy-on-Write multi-file span staging with Ring-0 Protected Sink sandboxing, Hop-0 `.cpp` wave containment, mandatory `[CoreRedirects]` closure for reflected `.uasset` symbol renames, toolchain-epoch witness quarantine, and native compiler/engine grading.
3. **Post-Discovery Compression (`sleep_v2.py`, `crystallizer.py`):** 4-Gate Anti-Sludge Sleep compiler lifting prompt literals (`$ARG_0`, `$ARG_1`), rejecting zero-entropy one-off renames/constants at `0` bytes, holding `K = 1` traces in a nursery before Two-Part MDL + Subsumption GC promotion, and inducing missing scope-register predicates from counterexamples.
4. **Neural Debugging & Transparency (`cog_frame.py`, `mcp_server.py`, `agy_hooks.py`, `viewer/`):** Exact `192 B` (`3 × 64 B` cache lines, `156 B` v1.1-compatible) split-ring frame with CRC32 and bi-valued symbolic scope enums, deterministic `replay_frame`, interactive HTML trace inspector, and stateless-request JSON-RPC 2.0 `cog-mcp/1.0` (`MCP-Protocol-Version: 2026-07-28`).

---

## Verified Empirical Results (`0 MB` VRAM)

All benchmark receipts are committed under [`results/`](results/BENCHMARK_RECEIPTS_SUMMARY.md) and graded by live `msvc_cl`, `clang++`, `python3`, or headless `blender` 5.1.

### 1. 32-Pack Zero-Forgetting Retention Sweep (`Qwen4-35B-A3B`, `N = 1..32`, `0 MB` VRAM)

Measured across 20 General C++20/Python retention tasks as mounted pack count scales from `N = 1` to `N = 32` ([`results/pillar4_32pack_sweep.json`](results/pillar4_32pack_sweep.json)):

| Arm | `N = 1` Pass | `N = 32` Pass | Forgetting Delta | Tokens @ `N = 32` | Notes |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **`A1` Prompt-Stuffing** | `70.0%` | `0.0%` | **`-70.0 pp`** | `46,253.1` | `20/20` HTTP 400 `context_overflow` for `N >= 8` |
| **`A2` Top-3 Chunk RAG** | `80.0%` | `85.0%` | `+5.0 pp` | `448.9` | Pulls distractor chunks into prompt |
| **`A5` CogSpec `direct_io`** | **`90.0%`** | **`90.0%`** | **`+0.0 pp`** | **`182.7`** | `253×` smaller than `A1`; `76.04 ms` 32-pack mount (`163` aligned reads) |

### 2. 32-Pack Domain Collision & `.pak` Override (`Panel B`, `N = 3` vs `N = 32`)

10 active domain tasks (5 UE5 + 3 Blender 5.x + 2 Pack #32 `.pak` override tasks with lexical distractors seeded across packs #3..#31, [`results/pillar4_collision_panel.json`](results/pillar4_collision_panel.json)):

| Arm | `N = 3` Pass | `N = 32` Pass | Drift Delta | Mean Tokens @ `N = 32` |
| :--- | :---: | :---: | :---: | :---: |
| **`A2` Top-3 Chunk RAG** | `10/10` (`100%`) | `9/10` (`90.0%`) | **`-10.0 pp`** (Blender distractor drift) | `2,801.4` |
| **`A5` CogSpec `direct_io` + `.pak` + Regs** | `9/10` (`90.0%`) | **`9/10` (`90.0%`)** | **`+0.0 pp`** (`3/3` Blender, `2/2` `.pak` overrides) | **`795.2`** (`3.5×` smaller) |

### 3. Counterfactual Scope-Register Ablation & Day-2 `0`-Token Wake → Sleep

- **Byte-Identical `±16`-Line Counterfactual Pairs (`Ternary-Bonsai-2.5-27B`, [`results/live_bonsai27b_cf_profiles.json`](results/live_bonsai27b_cf_profiles.json)):**
  - `A4` (registers ablated): **`4/8` (`50.0%`)** exact information-theoretic ceiling.
  - `A5` (split-ring registers active): **`6/8` (`75.0%`, `+25.0%`)** overall, **`4/4` (`100%`)** on long-range Access Scope (`private:` vs `public:` >120 lines above focus).
- **Combined 3B + 27B Wake → Day-2 Sleep Crystallization ([`results/live_wake_day1_3b_v2_profiles.json`](results/live_wake_day1_3b_v2_profiles.json)):**
  - `12/12` unseen Wake tasks + `4/4` renamed identifier Twins (`HeroRigMesh`, `AmbientAudio`, `PreviewBillboard`, `OpticMesh`) solved on Day 2 at **`0` neural tokens**.

### 4. Four-Pillar End-to-End Receipt ([`results/v2_four_pillar_receipt.json`](results/v2_four_pillar_receipt.json))

- **Read-Only `.uasset` Lens:** **`0.09 ms`** (`< 5 ms` budget), **`0` bytes mutated**, **`1.0` symbol closure ratio** (`>= 0.95`).
- **ACID `tx_staging`:** Hop-0 `.cpp` edit containment (`blast_radius_hop = 0`), **`100%` block** on un-redirected `.uasset` symbol rename (`0` disk writes), atomic commit with `[CoreRedirects]` verified by `msvc_cl`.
- **4-Gate `sleep_v2` & Epoch Replay:** Rejects one-off `"rename CPU to Bot"` / `"set MaxAmmo from 30 to 36"` at `0` bytes, promotes at `K >= 2` with Subsumption GC, quarantines `1/1` rule on compiler epoch shift, and completes an **`MCP 2026-07-28`** `stdio` JSON-RPC round-trip (5 tools in v2.0 receipt; expanded to 6 tools in v2.1 with `cog.lookup`).

---

## Live Trace Viewer ("RenderDoc for Thinking")

Explore captured `FrameProfile` receipts interactively—step through Ring-0 / Ring-3 registers, MemoryBus `CGXPACK1/2` hits, Crystallized Rules, and `OracleGate` compiler verdicts:

- **GitHub Pages (Live):** `https://nonlocalitydev.github.io/cogspec/viewer/frame_inspector.html`
- **Local Server:**
  ```bash
  python -m http.server 8000
  # Open http://localhost:8000/viewer/frame_inspector.html
  ```

---

## Repository Layout

```text
.
├── .agents/                  # Clean-room scientific firewall & skill workflows
├── .github/workflows/ci.yml  # Cross-platform Ubuntu + Windows CI
├── cartridges/               # Clean-room .cgx source cartridges (UE5 C++20, Blender 5.x)
├── integrations/antigravity/ # Portable Antigravity plugin template (MCP + lifecycle hooks)
├── results/                  # Curated empirical benchmark receipts (JSON + summary)
├── scripts/                  # Benchmark generators, CPU server helpers, v2 E2E verifier
├── src/cogspec/              # Microkernel, GRAPH_CSR, auto_index, tx_staging, sleep_v2, cog-mcp, agy_hooks
├── tasks/                    # Canary, Wake, Counterfactual Scope, and Pillar-4 task manifests
├── tests/                    # Zero-dependency unittest suite (24/24 tests)
├── viewer/                   # Single-file HTML FrameProfile Inspector
├── AGENTS.md                 # Workspace & isolation conventions
├── SPEC.md                   # CogSpec v2.0 Four-Pillar Specification
├── mcp_config.example.json   # Sample stdio MCP client config
└── pyproject.toml            # Zero-dependency package & console entrypoints
```
