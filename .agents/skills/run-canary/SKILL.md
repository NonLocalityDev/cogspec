---
name: run-canary
description: Compiles .cgx cartridges into 16KiB-aligned .cgx.pack files, runs microkernel unit tests, and verifies the 0-GPU LoadoutBench and CogSpec v2.0 suites.
---

# Run Canary Workflow (`/run-canary`)

1. Run `python -m unittest discover -s tests -v` to confirm `16 KiB` page alignment, `CogFrame192` (`192 B`) + `156 B` split-ring register isolation, `CGXPACK2` `direct_io` reads, read-only `.uasset` lens closure, ACID `tx_staging`, 4-Gate `sleep_v2`, `cog-mcp/1.0` stdio round-trip, and Protected Sink sandboxing.
2. Compile clean-room source cartridges into binary packs:
   ```bash
   python -m cogspec.cgx_pack cartridges/ue5-cpp-hygiene.cgx build/ue5-cpp-hygiene.cgx.pack
   python -m cogspec.cgx_pack cartridges/blender5-bpy-drift.cgx build/blender5-bpy-drift.cgx.pack
   ```
3. Verify the canary and v2.0 four-pillar end-to-end pipelines:
   ```bash
   python scripts/generate_20_canaries.py --verify
   python scripts/verify_v2_end_to_end.py --out build/v2_four_pillar_receipt.json
   ```
4. Execute `bash scripts/run_canary.sh` (or `scripts/run_canary.ps1` on Windows) for the 0-GPU dry-run verification.
