# CogSpec v2.0 & LoadoutBench

[![CogSpec CI](https://github.com/NonLocalityDev/cogspec/actions/workflows/ci.yml/badge.svg)](https://github.com/NonLocalityDev/cogspec/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
![VRAM: 0 MB](https://img.shields.io/badge/GPU%20VRAM-0%20MB%20(0--GPU)-brightgreen)
![Dependencies: Zero](https://img.shields.io/badge/Python%20Deps-0%20(stdlib)-informational)

**CogSpec v2.0** is a zero-dependency, `0-GPU` CPU + RAM + NVMe modular intelligence microkernel (`CGXPACK2`, `CogFrame192`, `GRAPH_CSR`, `tx_staging`, `sleep_v2`, `cog-mcp/1.0`) paired with **LoadoutBench**, a multi-arm coding benchmark graded by real native compilers (**MSVC `cl.exe` `/std:c++20 /W4 /WX`**, `clang++`) and **headless Blender 5.x**.

Built for interactive engine workflows where Unreal Engine 5 or Blender already owns the GPU: inference, memory indexing, scope tracking, ACID span patching, and rule distillation run strictly on CPU + SSD at **`0.0 MB` VRAM** without context-window rot.

---

## Four-Pillar Architecture

```mermaid
flowchart LR
    P1["Pillar 1: Exact Memory (CGXPACK2 direct_io + GRAPH_CSR + Read-Only .uasset Lens)"] --> P2["Pillar 2: Hard Verification (Off-Disk ACID tx_staging + CoreRedirects + OracleGate)"]
    P2 --> P3["Pillar 3: Post-Discovery Compression (sleep_v2 4-Gate MDL + Subsumption GC)"]
    P3 --> P4["Pillar 4: Transparency (CogFrame192 192B State + FrameInspector + cog-mcp 2026-07-28)"]
    P4 --> P1
```

1. **Exact Memory (`cgx_pack.py`, `graph_csr.py`):** `16 KiB`-aligned `CGXPACK2` 7-lump containers (backward compatible with `CGXPACK1`) using RAM-pinned `PAK_INDEX` + unbuffered `FILE_FLAG_NO_BUFFERING` / `O_DIRECT` (`direct_io`) `PAK_DATA` streaming, a 3-table incremental dependency graph (`Defines`, `References`, `Transforms`), Dark-Edge detection, and a zero-import read-only `.uasset` (`0x9E2A83C1`) perimeter lens.
2. **Hard Verification (`tx_staging.py`, `oracle_gate.py`):** Off-disk Copy-on-Write multi-file span staging with Ring-0 Protected Sink sandboxing (`*.Build.cs`, `*.uproject`, dotfiles), Hop-0 `.cpp` wave containment, mandatory `[CoreRedirects]` closure for reflected `.uasset` symbol renames, toolchain-epoch witness quarantine, and native compiler/engine grading.
3. **Post-Discovery Compression (`sleep_v2.py`, `crystallizer.py`):** 4-Gate Anti-Sludge Sleep compiler lifting prompt literals (`$ARG_0`, `$ARG_1`), rejecting zero-entropy one-off renames/constants at `0` bytes, holding `K = 1` traces in a nursery before Two-Part MDL + Subsumption GC promotion, and inducing missing scope-register predicates from counterexamples.
4. **Neural Debugging & Transparency (`cog_frame.py`, `mcp_server.py`, `viewer/`):** Exact `192 B` (`3 × 64 B` cache lines, `156 B` v1.1-compatible) split-ring frame with CRC32 and bi-valued symbolic scope enums, deterministic `replay_frame`, interactive HTML trace inspector, and stateless-request JSON-RPC 2.0 `cog-mcp/1.0` (`MCP-Protocol-Version: 2026-07-28`).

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

### 4. CogSpec v2.0 Four-Pillar End-to-End Receipt ([`results/v2_four_pillar_receipt.json`](results/v2_four_pillar_receipt.json))

- **Read-Only `.uasset` Lens:** **`0.09 ms`** (`< 5 ms` budget), **`0` bytes mutated**, **`1.0` symbol closure ratio** (`>= 0.95`).
- **ACID `tx_staging`:** Hop-0 `.cpp` edit containment (`blast_radius_hop = 0`), **`100%` block** on un-redirected `.uasset` symbol rename (`0` disk writes), atomic commit with `[CoreRedirects]` verified by `msvc_cl`.
- **4-Gate `sleep_v2` & Epoch Replay:** Rejects one-off `"rename CPU to Bot"` / `"set MaxAmmo from 30 to 36"` at `0` bytes, promotes at `K >= 2` with Subsumption GC, quarantines `1/1` rule on compiler epoch shift, and completes a 5-tool **`MCP 2026-07-28`** `stdio` JSON-RPC round-trip.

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

## 30-Second Quickstart (Zero Dependencies)

CogSpec uses Python 3.10+ standard library only (`0` third-party packages required):

```bash
git clone https://github.com/NonLocalityDev/cogspec.git
cd cogspec

# 1. Run all 20 unit tests (CGXPACK1/2, CogFrame192, .uasset lens, ACID tx, Sleep v2, cog-mcp)
CUDA_VISIBLE_DEVICES="" PYTHONPATH=src python -m unittest discover -s tests -v

# 2. Run the CogSpec v2.0 Four-Pillar end-to-end verification
CUDA_VISIBLE_DEVICES="" PYTHONPATH=src python scripts/verify_v2_end_to_end.py

# 3. Run the 20-task canary oracle suite
CUDA_VISIBLE_DEVICES="" PYTHONPATH=src python scripts/generate_20_canaries.py --verify
```

Optional editable install for CLI entrypoints (`cog-mcp`, `loadoutbench`):

```bash
pip install -e .
```

### Mounting `cog-mcp` (`MCP 2026-07-28`)

See [`mcp_config.example.json`](mcp_config.example.json). Exposes six deterministic `stdio` tools with strict JSON `outputSchema` and `structuredContent`:
`cog.index_workspace`, `cog.walk_chain`, `cog.inspect_span`, `cog.apply_verified_tx`, `cog.sleep_crystallize`, and **`cog.lookup`**.

### v2.1 Additions: Zero-Dep SQLite Auto-Index, Batched `cog.lookup`, & Antigravity Hooks

- **Local SQLite `auto_index` (`src/cogspec/auto_index.py`):** Pure-stdlib incremental (`mtime`) SQLite (`WAL`) index for C/C++ headers, Python/GDScript/Luau/Slang/shader files, Markdown `##`/`###` sections (`docs/`), and optional Blueprint metadata (`upsert_blueprints` preserves deep `detail` on shallow re-dumps). Stores databases under `~/.cache/cogspec/index/` (override with `COGSPEC_INDEX_DIR`), keeping workspaces clean.
- **Batched `cog.lookup` (`src/cogspec/mcp_server.py`):** Fetch cartridge entries (`.cgx`/`.cog`), SQLite `auto_index` hits, and `CogFrame192` line scopes in a single call, wrapped inside `<COG_DATA_FENCE trust="data-only">` with basic prompt-injection filtering.
- **Portable Antigravity Plugin (`integrations/antigravity/`):** Drop-in plugin template (`plugin.json`, `mcp_config.json`, `hooks.json`, `skills/`, `rules/`) powered by `cogspec.agy_hooks` (`cog-hooks`): catalog + strict-identifier prefetch, multi-root `.cog/registers.json`, scratch/empty-workspace no-op, optional declarative `.cog/oracle_rules.json`, and background-build-safe `[CogSpec ForgettingGuard]`.

---

## Repository Layout

```text
.
├── .agents/                  # Clean-room scientific firewall & skill workflows
├── .github/workflows/ci.yml  # Cross-platform Ubuntu + Windows CI
├── cartridges/               # Clean-room .cgx source cartridges (UE5 C++20, Blender 5.x)
├── integrations/antigravity/ # Portable Antigravity plugin template (MCP + lifecycle hooks)
├── results/                  # Curated empirical benchmark receipts (JSON + summary)
├── scripts/                  # Benchmark generators, CPU server helpers, v2.0 verifier
├── src/cogspec/              # Core microkernel, GRAPH_CSR, auto_index, tx_staging, sleep_v2, cog-mcp, agy_hooks
├── tasks/                    # Canary, Wake, Counterfactual Scope, and Pillar-4 task manifests
├── tests/                    # Zero-dependency unittest suite (20/20 tests)
├── viewer/                   # Single-file HTML FrameProfile Inspector
├── AGENTS.md                 # Workspace & isolation conventions
├── SPEC.md                   # CogSpec v2.0 Four-Pillar Specification
├── mcp_config.example.json   # Sample stdio MCP client config
└── pyproject.toml            # Zero-dependency package & console entrypoints
```
