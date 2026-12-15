#!/usr/bin/env bash
set -euo pipefail

echo "[CogSpec] Bootstrapping 0-GPU CPU inference server (openset-llm + Ternary-Bonsai-2-27B)..."
export CUDA_VISIBLE_DEVICES=""

if ! command -v openset-llm >/dev/null 2>&1; then
  echo "Installing openset-llm (plain CPU ternary SIMD runtime, ~8 GB RAM target)..."
  curl -fsSL https://raw.githubusercontent.com/opensetlabs/openset-llm/main/get.sh | bash
fi

echo "Starting openset-llm on http://127.0.0.1:8080/v1 with 0 GPU..."
openset-llm serve --model bonsai-2-27b --host 127.0.0.1 --port 8080
