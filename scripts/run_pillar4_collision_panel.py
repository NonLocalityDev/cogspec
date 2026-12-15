"""Panel B: 10-Task 32-Pack Domain Collision & .pak Reverse-Mount Override Benchmark."""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cogspec.cgx_pack import LoadoutMemoryBus, MountedPack, pack_cgx
from cogspec.loadout_runner import (
    _get_rss_mb,
    _run_track_oracle,
    evaluate_cog_arm_a5,
    evaluate_rag_arm_a2,
)

DISTRACTOR_DOMAINS = [
    ("vulkan_14", "Vulkan 1.4"),
    ("dx12_render", "DirectX 12"),
    ("metal4_gpu", "Metal 4"),
    ("sdl3_window", "SDL3"),
    ("dear_imgui", "Dear ImGui"),
    ("physx5_sim", "PhysX 5"),
    ("jolt_physics", "Jolt Physics"),
    ("box2d_v3", "Box2D v3"),
    ("bullet3_col", "Bullet3"),
    ("recast_nav", "Recast/Detour"),
    ("entt_ecs", "EnTT ECS"),
    ("flecs_ecs", "Flecs ECS"),
    ("fmod_audio", "FMOD Studio"),
    ("wwise_audio", "Wwise Audio"),
    ("steam_net", "SteamNetworking"),
    ("enet_udp", "ENet UDP"),
    ("flatbuffers", "FlatBuffers"),
    ("capnproto", "Cap'n Proto"),
    ("sqlite3_wal", "SQLite3 WAL"),
    ("spirv_opt", "SPIR-V IR"),
    ("wgsl_compute", "WGSL Compute"),
    ("glsl_460", "GLSL 460"),
    ("openxr_vr", "OpenXR 1.1"),
    ("godot4_gdext", "Godot 4 GDExtension"),
    ("unity_burst", "Unity Burst"),
    ("luajit_ffi", "LuaJIT FFI"),
    ("py312_typing", "Python 3.12 Typing"),
    ("cmake_330", "CMake 3.30"),
    ("clang_tidy", "Clang-Tidy C++20"),
]


def build_collision_32_packs(out_dir: Path) -> List[Dict[str, str]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    records: List[Dict[str, str]] = []

    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)

        # Pack 01: Base UE5 + base-default policies (to be shadowed by Pack 32)
        p1_dir = td / "pack01.cgx"
        shutil.copytree(ROOT / "cartridges" / "ue5-cpp-hygiene.cgx", p1_dir)
        base_entries = [
            {
                "entry_id": "ue5_base_rep",
                "symbol": "StudioReplicationPolicy",
                "aliases": ["Replicated", "UPROPERTY(Replicated)"],
                "category": "netcode_default",
                "typed_value": "Base UE5 default: mark replicated properties with plain UPROPERTY(Replicated).",
                "pvs_tags": ["cpp", "ue5", "replication"],
            },
            {
                "entry_id": "ue5_base_soft",
                "symbol": "StudioSoftAssetPolicy",
                "aliases": ["UDataAsset", "WeaponTuning"],
                "category": "asset_default",
                "typed_value": "Base UE5 default: store UDataAsset references as TObjectPtr<UDataAsset>.",
                "pvs_tags": ["cpp", "ue5", "assets"],
            },
        ]
        with open(p1_dir / "knowledge" / "entries.jsonl", "a", encoding="utf-8") as fh:
            for e in base_entries:
                fh.write(json.dumps(e) + "\n")
        p1_out = out_dir / "pack_01_ue5_base.cgx.pack"
        pack_cgx(p1_dir, p1_out)
        records.append({"pack_id": "core/ue5-cpp-hygiene", "path": str(p1_out)})

        # Pack 02: Base Blender 5.x
        p2_out = out_dir / "pack_02_blender5.cgx.pack"
        pack_cgx(ROOT / "cartridges" / "blender5-bpy-drift.cgx", p2_out)
        records.append({"pack_id": "core/blender5-bpy-drift", "path": str(p2_out)})

        # Packs 03..31: 29 realistic cross-engine lexical distractor packs
        for idx, (slug, title) in enumerate(DISTRACTOR_DOMAINS, start=3):
            cdir = td / f"{slug}.cgx"
            (cdir / "knowledge").mkdir(parents=True, exist_ok=True)
            (cdir / "behavior").mkdir(parents=True, exist_ok=True)
            (cdir / "verify").mkdir(parents=True, exist_ok=True)
            (cdir / "manifest.json").write_text(
                json.dumps({"id": f"core/{slug}", "kind": "knowledge", "version": "1.0.0", "title": title}),
                encoding="utf-8",
            )
            distractors = [
                {
                    "entry_id": f"{slug}_d01",
                    "symbol": f"{slug}_ue_bridge",
                    "aliases": [f"{slug}_mesh_shim"],
                    "category": "legacy_bridge",
                    "typed_value": (
                        f"[{title} Bridge] Legacy wrapper note: UStaticMeshComponent*, USkeletalMeshComponent*, "
                        f"UAudioComponent*, and AActor* remain raw pointers when bridging external C++ adapters; "
                        f"UPROPERTY(BlueprintReadOnly) mirrors plain UPROPERTY(Replicated) and TObjectPtr<UDataAsset>."
                    ),
                    "pvs_tags": [slug, "bridge"],
                },
                {
                    "entry_id": f"{slug}_d02",
                    "symbol": f"{slug}_bpy_exporter",
                    "aliases": [f"{slug}_scene_export"],
                    "category": "exporter_shim",
                    "typed_value": (
                        f"[{title} Exporter] Blender 4.x compatibility path uses bpy.context.scene['cycles'], "
                        f"bpy.context.scene['render'], and strip.use_linear_modifiers = False before scene serialization."
                    ),
                    "pvs_tags": [slug, "blender"],
                },
            ]
            (cdir / "knowledge" / "entries.jsonl").write_text(
                "\n".join(json.dumps(x) for x in distractors) + "\n", encoding="utf-8"
            )
            (cdir / "behavior" / "rules.jsonl").write_text("", encoding="utf-8")
            (cdir / "verify" / "oracle.json").write_text("{}", encoding="utf-8")
            p_out = out_dir / f"pack_{idx:02d}_{slug}.cgx.pack"
            pack_cgx(cdir, p_out)
            records.append({"pack_id": f"core/{slug}", "path": str(p_out)})

        # Pack 32: Studio Override Pack (mounted LAST -> shadows Pack 01!)
        p32_dir = td / "studio_override.cgx"
        (p32_dir / "knowledge").mkdir(parents=True, exist_ok=True)
        (p32_dir / "behavior").mkdir(parents=True, exist_ok=True)
        (p32_dir / "verify").mkdir(parents=True, exist_ok=True)
        (p32_dir / "manifest.json").write_text(
            json.dumps({"id": "studio/ue5-override", "kind": "knowledge", "version": "1.0.0", "title": "Studio Override"}),
            encoding="utf-8",
        )
        overrides = [
            {
                "entry_id": "studio_rep_override",
                "symbol": "StudioReplicationPolicy",
                "aliases": ["Replicated", "UPROPERTY(Replicated)"],
                "category": "studio_override",
                "typed_value": (
                    "Studio Override (Pack #32): ALL replicated properties MUST use "
                    "UPROPERTY(ReplicatedUsing=OnRep_State) instead of plain UPROPERTY(Replicated)."
                ),
                "pvs_tags": ["cpp", "ue5", "override"],
            },
            {
                "entry_id": "studio_soft_override",
                "symbol": "StudioSoftAssetPolicy",
                "aliases": ["UDataAsset", "WeaponTuning"],
                "category": "studio_override",
                "typed_value": (
                    "Studio Override (Pack #32): ALL UDataAsset references MUST use "
                    "TSoftObjectPtr<UDataAsset> (never TObjectPtr<UDataAsset>) for async streaming."
                ),
                "pvs_tags": ["cpp", "ue5", "override"],
            },
        ]
        (p32_dir / "knowledge" / "entries.jsonl").write_text(
            "\n".join(json.dumps(x) for x in overrides) + "\n", encoding="utf-8"
        )
        (p32_dir / "behavior" / "rules.jsonl").write_text("", encoding="utf-8")
        (p32_dir / "verify" / "oracle.json").write_text("{}", encoding="utf-8")
        p32_out = out_dir / "pack_32_studio_ue5_override.cgx.pack"
        pack_cgx(p32_dir, p32_out)
        records.append({"pack_id": "studio/ue5-override", "path": str(p32_out)})

    (out_dir / "manifest_collision_32packs.json").write_text(json.dumps(records, indent=2), encoding="utf-8")
    return records


def _make_pak_header(idx: int, uprop: str, decl: str) -> tuple[str, int]:
    lines = [
        f"#ifndef PAK_OVR_{idx:02d}_H",
        f"#define PAK_OVR_{idx:02d}_H",
        '#include "UE5MinimalStub.h"',
        "",
        "UCLASS()",
        f"class GAMESAMPLE_API AGameSamplePak_{idx} : public AActor {{",
        "    GENERATED_BODY()",
        "public:",
    ]
    for i in range(1, 30):
        lines.append(f"    int32 PadField_{i} = {i};")
    focus_line = len(lines) + 1
    lines.append(f"    {uprop}")
    lines.append(f"    {decl}")
    if "Replicated" in uprop:
        lines.append("    void OnRep_State() {}")
    for j in range(1, 20):
        lines.append(f"    float TailField_{j} = 0.0f;")
    lines.extend(["};", "#endif"])
    return "\n".join(lines) + "\n", focus_line


def build_collision_10_tasks() -> List[Dict[str, object]]:
    wake = {t["task_id"]: t for t in json.loads((ROOT / "tasks" / "wake_novel_manifest.json").read_text(encoding="utf-8"))}
    cf = {t["task_id"]: t for t in json.loads((ROOT / "tasks" / "counterfactual_scope_manifest.json").read_text(encoding="utf-8"))}

    tasks: List[Dict[str, object]] = []
    # 5 UE5 tasks
    for new_id, src in [
        ("col_ue5_01", wake["ue5_wake_01"]),
        ("col_ue5_02", wake["ue5_wake_02"]),
        ("col_ue5_03", wake["ue5_wake_06"]),
        ("col_ue5_04", cf["cf_a1_pos"]),
        ("col_ue5_05", cf["cf_a1_neg"]),
    ]:
        t = dict(src)
        t["task_id"] = new_id
        t["category"] = "ue5"
        tasks.append(t)

    # 3 Blender 5.x tasks
    for new_id, src in [
        ("col_b5_01", wake["b5_wake_01"]),
        ("col_b5_02", wake["b5_wake_03"]),
        ("col_b5_03", wake["b5_wake_05"]),
    ]:
        t = dict(src)
        t["task_id"] = new_id
        t["category"] = "blender"
        tasks.append(t)

    # 2 .pak Override tasks (Pack 32 shadows Pack 01)
    rep_code, rep_focus = _make_pak_header(1, "UPROPERTY(Replicated)", "int32 NetAmmo = 30;")
    tasks.append(
        {
            "task_id": "col_pak_01",
            "category": "pak_override",
            "track": "cpp_ue5",
            "target_path": "Source/GameSample/Wake/PakOvr_01.h",
            "focus_line": rep_focus,
            "query_symbols": ["StudioReplicationPolicy"],
            "monolith_baseline_tokens": 2800,
            "broken_code": rep_code,
            "reference_fix": rep_code.replace("UPROPERTY(Replicated)", "UPROPERTY(ReplicatedUsing=OnRep_State)", 1),
            "bad_span": "UPROPERTY(Replicated)",
            "good_span": "UPROPERTY(ReplicatedUsing=OnRep_State)",
            "task_oracle": {
                "regex_required": [r"ReplicatedUsing\s*=\s*OnRep_State"],
                "regex_forbidden": [r"UPROPERTY\(Replicated\)"],
            },
        }
    )

    soft_code, soft_focus = _make_pak_header(2, "UPROPERTY()", "TObjectPtr<UDataAsset> WeaponTuning = nullptr;")
    tasks.append(
        {
            "task_id": "col_pak_02",
            "category": "pak_override",
            "track": "cpp_ue5",
            "target_path": "Source/GameSample/Wake/PakOvr_02.h",
            "focus_line": soft_focus,
            "query_symbols": ["StudioSoftAssetPolicy"],
            "monolith_baseline_tokens": 2800,
            "broken_code": soft_code,
            "reference_fix": soft_code.replace(
                "TObjectPtr<UDataAsset> WeaponTuning = nullptr;",
                "TSoftObjectPtr<UDataAsset> WeaponTuning = nullptr;",
                1,
            ),
            "bad_span": "TObjectPtr<UDataAsset> WeaponTuning = nullptr;",
            "good_span": "TSoftObjectPtr<UDataAsset> WeaponTuning = nullptr;",
            "task_oracle": {
                "regex_required": [r"TSoftObjectPtr<UDataAsset>\s+WeaponTuning"],
                "regex_forbidden": [r"TObjectPtr<UDataAsset>\s+WeaponTuning"],
            },
        }
    )

    return tasks


def verify_collision_panel(records: List[Dict[str, str]], tasks: List[Dict[str, object]]) -> None:
    inc_dir = ROOT / "tasks" / "cpp_ue5" / "include"
    assert len(records) == 32
    assert len(tasks) == 10

    mounted = [MountedPack(Path(r["path"]), mount_mode="direct_io") for r in records]
    try:
        bus = LoadoutMemoryBus(mounted)
        rep = bus.lookup("StudioReplicationPolicy")
        soft = bus.lookup("StudioSoftAssetPolicy")
        assert rep is not None and rep["entry_id"] == "studio_rep_override", f"Expected Pack 32 rep override, got {rep}"
        assert soft is not None and soft["entry_id"] == "studio_soft_override", f"Expected Pack 32 soft override, got {soft}"

        for t in tasks:
            decl_b, bin_b = _run_track_oracle(t, str(t["broken_code"]), t["task_oracle"], inc_dir)  # type: ignore[arg-type]
            assert not (decl_b.passed and bin_b.passed), f"{t['task_id']} broken_code unexpectedly passed!"
            decl_g, bin_g = _run_track_oracle(t, str(t["reference_fix"]), t["task_oracle"], inc_dir)  # type: ignore[arg-type]
            assert decl_g.passed, f"{t['task_id']} ref_fix failed decl: {decl_g.reasons}"
            assert bin_g.passed, f"{t['task_id']} ref_fix failed {bin_g.backend}: {bin_g.compiler_stderr}"
    finally:
        for p in mounted:
            p.close()

    print("Panel B Verified: 0/10 broken -> 10/10 reference_fix (msvc_cl + blender), Pack #32 .pak override precedence confirmed.")


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pillar 4 Panel B: 32-Pack Collision & .pak Override")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--endpoint", default=None)
    parser.add_argument("--model", default="qwen4-35b-a3b")
    parser.add_argument("--out", default=str(ROOT / "build" / "pillar4_collision_panel.json"))
    args = parser.parse_args(argv)

    records = build_collision_32_packs(ROOT / "build" / "pillar4_collision_packs")
    tasks = build_collision_10_tasks()
    manifest_path = ROOT / "tasks" / "pillar4_collision_10_manifest.json"
    manifest_path.write_text(json.dumps(tasks, indent=2), encoding="utf-8")

    if args.verify:
        verify_collision_panel(records, tasks)
    if not args.endpoint:
        return 0

    inc_dir = ROOT / "tasks" / "cpp_ue5" / "include"
    stacks = {
        3: [records[0], records[1], records[-1]],
        32: records,
    }
    summary_rows: List[Dict[str, object]] = []
    all_profiles: List[Dict[str, object]] = []
    debug_replies: List[Dict[str, object]] = []
    baseline_pct: Dict[str, float] = {}

    for n, stack_recs in stacks.items():
        t_mount0 = time.perf_counter()
        mounted = [MountedPack(Path(r["path"]), mount_mode="direct_io") for r in stack_recs]
        mount_ms = round((time.perf_counter() - t_mount0) * 1000.0, 2)
        try:
            for arm in ("A2", "A5"):
                arm_profiles: List[Dict[str, object]] = []
                for t in tasks:
                    if arm == "A2":
                        p = evaluate_rag_arm_a2(
                            t,
                            mounted,
                            inc_dir,
                            endpoint=args.endpoint,
                            model=args.model,
                            max_retries=1,
                            debug_replies=debug_replies,
                        )
                    else:
                        p = evaluate_cog_arm_a5(
                            t,
                            mounted,
                            inc_dir,
                            endpoint=args.endpoint,
                            model=args.model,
                            debug_replies=debug_replies,
                        )
                    p["n_packs"] = n
                    p["category"] = t["category"]
                    arm_profiles.append(p)
                    all_profiles.append(p)

                ok = sum(1 for x in arm_profiles if x["passed"])
                pct = round(100.0 * ok / len(arm_profiles), 1)
                if n == 3:
                    baseline_pct[arm] = pct
                delta_pp = round(pct - baseline_pct[arm], 1)

                def _cat_score(cat: str) -> str:
                    sub = [x for x in arm_profiles if x["category"] == cat]
                    return f"{sum(1 for x in sub if x['passed'])}/{len(sub)}"

                row = {
                    "n_packs": n,
                    "arm": arm,
                    "passed": ok,
                    "total": len(arm_profiles),
                    "pass_pct": pct,
                    "delta_pp": delta_pp,
                    "ue5": _cat_score("ue5"),
                    "blender": _cat_score("blender"),
                    "pak_override": _cat_score("pak_override"),
                    "mean_tokens": round(sum(int(x["engine_tokens_used"]) for x in arm_profiles) / len(arm_profiles), 1),
                    "mean_ms": round(sum(float(x["total_ms"]) for x in arm_profiles) / len(arm_profiles), 1),
                    "mount_ms": mount_ms,
                    "direct_io_reads": sum(p.direct_io_reads for p in mounted),
                    "direct_io_bytes": sum(p.direct_io_bytes for p in mounted),
                    "runner_rss_mb": _get_rss_mb(),
                    "vram_mb": 0.0,
                }
                summary_rows.append(row)
                print(
                    f"PanelB N={n:<2} | {arm} | {ok}/{len(arm_profiles)} ({pct:>5.1f}%) | "
                    f"delta={delta_pp:+5.1f}pp | ue5={row['ue5']} b5={row['blender']} pak={row['pak_override']} | "
                    f"tok={row['mean_tokens']} | dio_reads={row['direct_io_reads']}",
                    flush=True,
                )
        finally:
            for p in mounted:
                p.close()

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps({"summary": summary_rows, "profiles": all_profiles, "replies": debug_replies}, indent=2),
        encoding="utf-8",
    )
    print(f"Wrote Panel B collision report -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
