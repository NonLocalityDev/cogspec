# LoadoutBench — 0-GPU CPU+RAM+SSD Benchmark Receipts

All local runs executed with `CUDA_VISIBLE_DEVICES=""` and `0 MB` GPU VRAM on native Windows MSVC `cl.exe` (`/std:c++20 /Zs /W4 /WX`) and headless Blender 5.1.

## 1. Offline Microkernel & Oracle Verification
- `python -m unittest discover -s tests -v`: **20/20 passed** across v1.1 + v2.0 suites (see Section 6; v1.1 baseline was **14/14 passed** including `editoronly_data_scope`, dual `/DWITH_EDITORONLY_DATA=0` & `=1`, fenced span patching, `$ID_0` anti-unification, IP-hygiene scan).
- `scripts/generate_wake_suite.py --verify`: **`0/12` Wake + `0/4` Twins Day-1 $\to$ `12/12` Wake + `4/4` Renamed Twins Day-2 @ `0` tokens**.
- `scripts/generate_counterfactual_pairs.py --verify`: **`4/4` pairs 100% byte-identical `A4` prompts**, `0/8` Day-1 bypass, `8/8` `reference_fix` pass native `msvc_cl`.

## 2. 3B (`qwen2.5-coder-3b`) Before vs. After Harness Fix
- **v1 (`build/live_wake_day1_profiles.json`):** `A1=6/12`, `A4=6/12`, `A5=5/12` (`0/6` UE5 due to `123:` line-prefix + JSON quote escaping).
- **v2 (`results/live_wake_day1_3b_v2_profiles.json`):** Verbatim `±16` slice + LOD-1 + `<<<BAD/>>>GOOD/<<<END`:
  - `A4`: `9/12` (`75.0%`), `463.7` mean tokens, `9.23 s`, `0/12` `patch_apply_no_op`
  - `A5`: `9/12` (`75.0%`), `515.6` mean tokens, `9.16 s`, **`6/6` UE5**, `0/12` `patch_apply_no_op`
  - Day-2 Sleep Crystallization (`$ID_0` anti-unification): **`9/9` solved Wake + `4/4` renamed Twins (`HeroRigMesh`, `AmbientAudio`, `PreviewBillboard`, `OpticMesh`) @ `0` tokens**.
- **3B Unfiltered 3-Fact + Scope Controls (`build/live_3b_scope_controls_profiles.json`):** `A4=5/16 (31.2%)` vs `A5=6/16 (37.5%)`.

## 3. Bonsai 27B (`Ternary-Bonsai-2.5-27B-Q2_0.gguf`, `7.146 GB`)
- **Targeted 5-Task `A5` Receipt (`build/live_bonsai27b_targeted5_profiles.json`):**
  - **`5/5` (`100.0%`)** on `ue5_wake_01`, `b5_wake_01`, `b5_wake_03`, `b5_wake_04`, `b5_wake_05` (`422.4` mean tokens, `138.0 s` mean latency, `0` `<think>` leaks, `0/5` no-op, `7,758.4 MB` RAM, `0 MB` VRAM).
  - Combined live 3B + 27B Sleep Crystallization (`build/live_combined_wake_traces.jsonl`): **`12/12` Wake + `4/4` Renamed Twins @ `0` tokens**.
- **Byte-Identical Counterfactual Ablation (`results/live_bonsai27b_cf_profiles.json`):**
  - `A4` (no 156B registers): **`4/8` (`50.0%`)** exact information-theoretic ceiling (`908.2` mean tok, `431.6 s`).
  - `A5` (`156 B` registers): **`6/8` (`75.0%`, `+25.0%`)** — **`4/4` (`100%`)** on Access Scope Pair A (`private:` vs `public:`), `2/4` on Preprocessor Guard Pair B (`prompt_tok=952–960`, `comp_tok=46–48`, `0/8` no-op).
  - Pair-B re-run with `editoronly_data_scope` + `--reasoning-budget 0` (`build/live_bonsai27b_pair_b_a5_profiles.json`): `2/4` (`cf_b1_neg`, `cf_b2_neg` passed; `cf_b1_pos`, `cf_b2_pos` converted `TObjectPtr` but skipped `#if WITH_EDITORONLY_DATA`).

## 4. `Qwen4-35B-A3B` (`UD-IQ2_XXS`, `21.79 GB` 2-Shard 0-GPU + SSD Engram)
- **3-Tier Mode (`--load-mode mmap --lazy-mode on -ot per_layer_token_embd=CPU`):**
  - Cold `ue5_wake_01` (`build/live_qwen4_bench1_profiles.json`): **`1/1` (`PASS`, `msvc_cl`)**, `7.40 tok/s` prefill, `4.33 tok/s` decode, `10,503 MB` RAM, `0 MB` VRAM.
  - Warm 3-Task Scope Gate after `--presence-penalty 0.0` + tightened precondition (`results/live_qwen4_gate3_profiles.json`): **`3/3` (`100.0%`)** (`ue5_wake_01`, `cf_a1_pos`, `cf_a1_neg`) with **zero** hallucinated `AllowPrivateAccess` or `#if WITH_EDITORONLY_DATA`, **`32.9–41.9 tok/s` prefill**, **`6.54–7.33 tok/s` decode**, `33.7 s` mean latency, `11,084 MB` RAM, `0 MB` VRAM.

## 5. Pillar 4 — `direct_io` (`FILE_FLAG_NO_BUFFERING`) & 32-Cartridge Zero-Forgetting Sweep
- **Offline Microkernel (`15/15` unit tests passing, `0/20 -> 20/20` Retention Suite on `msvc_cl` + `python3`):**
  - `N=32` `mmap`: `196.36 ms` mount, `26.25 MB` RSS
  - `N=32` `direct_io` (`16 KiB`-aligned Windows `FILE_FLAG_NO_BUFFERING`): **`76.04 ms` mount**, `25.74 MB` RSS, `163` reads, `2,670,592` aligned bytes.
- **Live `Qwen4-35B-A3B` `N = 1, 4, 8, 16, 32` Panel A — Retention Sweep (`results/pillar4_32pack_sweep.json`, `0 MB` VRAM):**
  - `A1` (Prompt-Stuffing): `70.0%` (`N=1, 4`) $\to$ **`0.0%` (`-70.0 pp`, `20/20` HTTP 400 `context_overflow`)** at `N=8, 16, 32` (`46,253.1` tok at `N=32`).
  - `A2` (Top-3 Chunk RAG): `80.0%` (`N=1`) $\to$ `85.0%` (`N=4..32`, `+5.0 pp`, `448.9` tok).
  - `A5` (`direct_io` Loadout, track-isolated): **`18/20` (`90.0%`)**, **`+0.0 pp` forgetting across `N = 1..32`**, **`182.7` mean tokens invariant** (`253×` smaller than `A1` at `N=32`, `< ½` of `A2`'s tokens), `0` overflows, `163` `direct_io` reads at `N=32`, `10.2 s` mean latency.

- **Live `Qwen4-35B-A3B` Panel B — 10-Task 32-Pack Domain Collision & `.pak` Override (`results/pillar4_collision_panel.json`, `0 MB` VRAM):**
  - `N=3` `A2` (Top-3 RAG): `10/10` (`100.0%`, `ue5=5/5`, `b5=3/3`, `pak=2/2`, `2,701.9` tok)
  - `N=32` `A2` (Top-3 RAG): `9/10` (**`90.0%`, `-10.0 pp` distractor drift**, `b5=2/3`, `2,801.4` tok)
  - `N=3` `A5` (`direct_io` + `.pak` + `156 B` reg): `9/10` (`90.0%`, `ue5=4/5`, `b5=3/3`, `pak=2/2`, `795.2` tok)
  - `N=32` `A5` (`direct_io` + `.pak` + `156 B` reg): **`9/10` (`90.0%`, `+0.0 pp` drift**, `ue5=4/5`, `b5=3/3`, `pak=2/2`, **`795.2` tok invariant** — `3.5×` fewer tokens than `A2`, `502` `direct_io` reads).

## 6. CogSpec v2.0 Four-Pillar Verification (`CGXPACK2`, `CogFrame192`, `cog-mcp/1.0`)
- **`python -m unittest discover -s tests -v`:** **`20/20` passed** (`48.2 s`), 100% backward compatible with `CGXPACK1` and `test_repo_is_ip_clean`.
- **End-to-End 4-Pillar Receipt (`results/v2_four_pillar_receipt.json`, `0 MB` VRAM, native `msvc_cl` + headless `blender` 5.1):**
  - `CogFrame192`: exact `192 B` (`3 × 64 B` cache lines), CRC32 verified, Ring-3 isolation, explicit bi-valued enums.
  - `CGXPACK2`: `16 KiB`-aligned 7-lump container (`GRAPH_CSR`, `LENSES`, `direct_io` `PAK_DATA`).
  - Read-Only `.uasset` Lens: **`0.09 ms`** (`< 5 ms`), **`0` bytes mutated**, **`1.0` closure ratio** (`>= 0.95`).
  - ACID `tx_staging`: Hop-0 `.cpp` containment (`blast_radius_hop=0`), `100%` block on un-redirected `.uasset` rename (`0` disk writes), atomic commit with `[CoreRedirects]` verified by `msvc_cl`.
  - 4-Gate `sleep_v2`: `0`-byte rejection of `"rename CPU to Bot"` / `"set MaxAmmo from 30 to 36"`, `K >= 2` nursery promotion, Subsumption GC byte shrinkage, Gate-4 counterexample predicate induction, toolchain-epoch witness quarantine.
  - `cog-mcp/1.0` (`MCP-Protocol-Version: 2026-07-28`): full JSON-RPC 2.0 `stdio` round-trip across all 5 `cog.*` tools with `structuredContent`.
