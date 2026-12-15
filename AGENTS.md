# AGENTS.md — CogSpec v2.0 & LoadoutBench Workspace Guide

This repository implements **CogSpec v2.0** (`CGXPACK2`, `CogFrame192`, `cog-mcp/1.0` `MCP-Protocol-Version: 2026-07-28`) and **LoadoutBench**, a `0-GPU` CPU+RAM+Storage modular intelligence microkernel and multi-arm benchmark suite.

## Critical Agent Conventions
1. **No Symlinks in `.agents/skills/`:** Keep all folders under `.agents/skills/` as real directories so skills index reliably across Linux, macOS, and Windows/WSL2.
2. **Read `.agents/rules/scientific-firewall.md` First:** Never use frontier LLM memory to author domain answers inside `cartridges/*.cgx/knowledge/`. All cartridge facts must trace to official documentation or local CPU compiler error-to-fix logs.
3. **Hardware Isolation (`0-GPU` Tier-0):** Timed benchmark runs MUST export `CUDA_VISIBLE_DEVICES=""` and target a local CPU inference server (`llama-server` / `openset-llm`). Never route benchmark inference arms through external IDE/CLI wrappers.

## Parallel Worktree Split
When delegating across non-overlapping tracks:
- **Track A (`src/cogspec/cgx_pack.py`, `graph_csr.py`, `tx_staging.py`):** Maintain the `16 KiB` (`0x4000`) page-aligned `CGXPACK2` 7-lump compiler (`CGXPACK1`-compatible), `direct_io` (`FILE_FLAG_NO_BUFFERING` / `O_DIRECT`) reader, 3-table `GRAPH_CSR`, read-only `.uasset` perimeter lens, and off-disk ACID multi-file `tx_staging`.
- **Track B (`src/cogspec/cog_frame.py`, `register_file.py`, `oracle_gate.py`, `sleep_v2.py`):** Maintain exact `192 B` (`3 × 64 B` cache lines, `156 B` v1.1-compatible) split-ring registers, bi-valued symbolic enum projections, Ring-0 Protected Sink denylist, and 4-Gate Anti-Sludge Sleep v2 crystallization.
- **Track C (`tasks/`, `src/cogspec/loadout_runner.py`, `mcp_server.py`):** Maintain `LoadoutBench` multi-arm sweeps, 32-pack scaling/collision panels, and the `cog-mcp/1.0` stdio server.
- **Track D (`viewer/frame_inspector.html`):** Maintain the single-file "RenderDoc for Thinking" `CogFrame192` / `FrameProfile` trace debugger with zero console errors.

## Verification Loop
Run `python -m unittest discover -s tests -v` and `python scripts/verify_v2_end_to_end.py` after every change. Every commit must keep unit tests, `CGXPACK1`/`CGXPACK2` page-alignment checks, and IP/path hygiene scans green.
