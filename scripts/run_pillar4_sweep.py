"""Pillar 4 Sweep Runner: N = 1, 4, 8, 16, 32 cartridges on direct_io vs A1 prompt-stuffing & A2 RAG."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cogspec.cgx_pack import LoadoutMemoryBus, MountedPack
from cogspec.loadout_runner import (
    _get_rss_mb,
    evaluate_cog_arm_a5,
    evaluate_monolith_arm_a1,
    evaluate_rag_arm_a2,
)


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pillar 4 32-Cartridge Zero-Forgetting Sweep")
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--model", default="qwen4-35b-a3b")
    parser.add_argument("--n-values", default="1,4,8,16,32")
    parser.add_argument("--arms", default="A1,A2,A5")
    parser.add_argument("--merge-into", default=None)
    parser.add_argument("--out", default=str(ROOT / "build" / "pillar4_32pack_sweep.json"))
    args = parser.parse_args(argv)

    records = json.loads((ROOT / "build" / "pillar4_packs" / "manifest_32packs.json").read_text(encoding="utf-8"))
    tasks = json.loads((ROOT / "tasks" / "pillar4_retention_20_manifest.json").read_text(encoding="utf-8"))
    inc_dir = ROOT / "tasks" / "cpp_ue5" / "include"
    n_vals = [int(x.strip()) for x in args.n_values.split(",") if x.strip()]
    arms = [a.strip().upper() for a in args.arms.split(",") if a.strip()]

    summary_rows: List[Dict[str, object]] = []
    all_profiles: List[Dict[str, object]] = []
    baseline_pass: Dict[str, float] = {}

    for n in n_vals:
        t_mount0 = time.perf_counter()
        mounted = [MountedPack(Path(r["path"]), mount_mode="direct_io") for r in records[:n]]
        mount_ms = round((time.perf_counter() - t_mount0) * 1000.0, 2)
        try:
            bus = LoadoutMemoryBus(mounted)
            probe_sym = records[n - 1]["probe_symbol"]
            probe_hit = bus.lookup(probe_sym)
            assert probe_hit is not None and probe_hit["symbol"] == probe_sym

            for arm in arms:
                arm_profiles: List[Dict[str, object]] = []
                for t in tasks:
                    if arm == "A1":
                        p = evaluate_monolith_arm_a1(t, mounted, inc_dir, endpoint=args.endpoint, model=args.model)
                    elif arm == "A2":
                        p = evaluate_rag_arm_a2(
                            t, mounted, inc_dir, endpoint=args.endpoint, model=args.model, max_retries=1
                        )
                    elif arm == "A5":
                        p = evaluate_cog_arm_a5(t, mounted, inc_dir, endpoint=args.endpoint, model=args.model)
                    else:
                        raise ValueError(f"Unsupported arm: {arm}")
                    p["n_packs"] = n
                    arm_profiles.append(p)
                    all_profiles.append(p)

                ok = sum(1 for x in arm_profiles if x["passed"])
                pct = round(100.0 * ok / len(arm_profiles), 1)
                if n == n_vals[0]:
                    baseline_pass[arm] = pct
                delta_pp = round(pct - baseline_pass[arm], 1)
                mean_tok = round(sum(int(x["engine_tokens_used"]) for x in arm_profiles) / len(arm_profiles), 1)
                mean_ms = round(sum(float(x["total_ms"]) for x in arm_profiles) / len(arm_profiles), 1)
                dio_reads = sum(p.direct_io_reads for p in mounted)
                dio_bytes = sum(p.direct_io_bytes for p in mounted)
                overflows = sum(
                    1 for x in arm_profiles if any("context_overflow" in r for r in x.get("oracle_reasons", []))
                )
                row = {
                    "n_packs": n,
                    "arm": arm,
                    "passed": ok,
                    "total": len(arm_profiles),
                    "pass_pct": pct,
                    "delta_pp": delta_pp,
                    "mean_tokens": mean_tok,
                    "mean_ms": mean_ms,
                    "mount_ms": mount_ms,
                    "runner_rss_mb": _get_rss_mb(),
                    "vram_mb": 0.0,
                    "direct_io_reads": dio_reads,
                    "direct_io_bytes": dio_bytes,
                    "context_overflows": overflows,
                }
                summary_rows.append(row)
                print(
                    f"N={n:<2} | {arm:<2} | {ok:>2}/{len(arm_profiles)} ({pct:>5.1f}%) | "
                    f"delta={delta_pp:+5.1f}pp | tok={mean_tok:>7.1f} | ms={mean_ms:>8.1f} | "
                    f"dio_reads={dio_reads} | ovf={overflows}",
                    flush=True,
                )
        finally:
            for p in mounted:
                p.close()

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if args.merge_into and Path(args.merge_into).exists():
        existing = json.loads(Path(args.merge_into).read_text(encoding="utf-8"))
        ran_keys = {(int(r["n_packs"]), str(r["arm"])) for r in summary_rows}
        ran_arm_names = {str(p["arm"]) for p in all_profiles}
        ran_ns = {int(n) for n in n_vals}
        kept_summary = [
            r for r in existing.get("summary", [])
            if (int(r["n_packs"]), str(r["arm"])) not in ran_keys
        ]
        kept_profiles = [
            p for p in existing.get("profiles", [])
            if not (int(p.get("n_packs", -1)) in ran_ns and str(p.get("arm")) in ran_arm_names)
        ]
        summary_rows = sorted(kept_summary + summary_rows, key=lambda r: (int(r["n_packs"]), str(r["arm"])))
        all_profiles = kept_profiles + all_profiles
    out_path.write_text(json.dumps({"summary": summary_rows, "profiles": all_profiles}, indent=2), encoding="utf-8")
    print(f"Wrote Pillar 4 sweep report -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
