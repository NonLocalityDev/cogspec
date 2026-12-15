---
trigger: always_on
description: Enforces clean-room scientific separation between frontier agent harness development and 0-GPU CogSpec benchmark data.
---

# Scientific Firewall Rule (Always On)

1. **Harness vs. Cartridge Separation:** You may freely write, refactor, and optimize Python/Rust microkernel code (`src/`), deterministic parsers, test runners (`tests/`), and the HTML trace viewer (`viewer/`).
2. **Clean-Room Cartridge Facts Only:** Never populate `cartridges/*.cgx/knowledge/entries.jsonl` from unverified LLM Parametric memory. Every entry must cite an official release note, header contract, or deterministic compiler diagnostic.
3. **Zero GPU Leakage in Timed Runs:** Ensure `CUDA_VISIBLE_DEVICES=""` is set inside `loadout_runner.py` and `scripts/run_canary.sh` for Arms `A1` through `A5`.
4. **No Proxy Abuse:** Arm `A6` (Frontier Cloud Baseline) must only use a standard external API key configured by the user (`GEMINI_API_KEY` or `OPENAI_API_KEY`), never the Antigravity IDE/CLI session itself.
