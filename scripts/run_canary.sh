#!/usr/bin/env bash
set -euo pipefail
export CUDA_VISIBLE_DEVICES=""
export PYTHONPATH="src:${PYTHONPATH:-}"
mkdir -p build

echo "[1/3] Running CogSpec v2.0 Microkernel Unit Tests..."
python3 -m unittest discover -s tests -v

echo "[2/3] Packing 16 KiB-aligned .cgx.pack cartridges & running 20 Canary Oracles..."
python3 -m cogspec.cgx_pack cartridges/ue5-cpp-hygiene.cgx build/ue5-cpp-hygiene.cgx.pack
python3 -m cogspec.cgx_pack cartridges/blender5-bpy-drift.cgx build/blender5-bpy-drift.cgx.pack
python3 scripts/generate_20_canaries.py --verify

echo "[3/3] FrameProfile receipts written to build/canary_frame_profiles.json"
echo "Open viewer/frame_inspector.html in your browser to inspect."
