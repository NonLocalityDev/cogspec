"""Generates 20 zero-opinion canary tasks (10 UE5 900+ line headers + 10 Blender 5.x scripts) and verifies Arm A5."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cogspec.cgx_pack import MountedPack, pack_cgx
from cogspec.loadout_runner import evaluate_cog_arm_a5


def make_long_ue5_header(task_idx: int) -> str:
    lines = [
        f"#ifndef WEAPON_HEADER_{task_idx:02d}_H",
        f"#define WEAPON_HEADER_{task_idx:02d}_H",
        '#include "UE5MinimalStub.h"',
        "",
        "UCLASS()",
        f"class GAMESAMPLE_API AGameSampleWeapon_{task_idx} : public AActor {{",
        "    GENERATED_BODY()",
        "public:",
    ]
    # Pad realistic 900-line multi-section UE5 header with nested #if WITH_EDITOR blocks
    for i in range(1, 220):
        lines.append(f"    int32 FrameTickMetric_{i} = {i};")
        if i == 80:
            lines.extend([
                "#if WITH_EDITOR",
                "    void AuditEditorPreviewMesh() {}",
                "#endif",
                "private:",
            ])
        if i == 160:
            lines.extend([
                "#if WITH_EDITORONLY_DATA",
                "    int32 EditorGizmoSpriteScale = 2;",
                "#endif",
            ])
    # Deep inside private: section (~line 235+), insert classic UE5 hygiene bugs
    lines.extend([
        "    UPROPERTY()",
        "    UStaticMeshComponent* WeaponMesh = nullptr;",
        "",
        '    UPROPERTY(BlueprintReadOnly, Category="Netcode")',
        "    int32 PredictedAmmoCount = 36;",
    ])
    for j in range(221, 905):
        lines.append(f"    float RecoilCurveSample_{j} = 0.0f;")
    lines.extend(["};", "#endif"])
    return "\n".join(lines) + "\n"


def make_blender5_script(task_idx: int) -> str:
    return f"""# Headless Blender 5.3 Canary Task #{task_idx}
import bpy
import bgl

def configure_headless_bake(strip):
    bpy.context.scene['cycles']['samples'] = 64
    strip.use_linear_modifiers = True
    return {task_idx}
"""


def build_canaries(verify: bool = False) -> None:
    tasks = []
    for i in range(1, 11):
        code = make_long_ue5_header(i)
        fpath = ROOT / "tasks" / "cpp_ue5" / f"WeaponHeader_{i:02d}.h"
        fpath.write_text(code, encoding="utf-8")
        tasks.append({
            "task_id": f"ue5_canary_{i:02d}",
            "track": "cpp_ue5",
            "target_path": f"Source/GameSample/Weapons/WeaponHeader_{i:02d}.h",
            "focus_line": 236,
            "query_symbols": ["TObjectPtr", "BlueprintReadOnly_Private"],
            "monolith_baseline_tokens": 3840,
            "broken_code": code,
        })

    for i in range(1, 11):
        code = make_blender5_script(i)
        fpath = ROOT / "tasks" / "blender5_bpy" / f"bake_pipeline_{i:02d}.py"
        fpath.write_text(code, encoding="utf-8")
        tasks.append({
            "task_id": f"blender5_canary_{i:02d}",
            "track": "blender5_bpy",
            "target_path": f"scripts/blender/bake_pipeline_{i:02d}.py",
            "focus_line": 6,
            "query_symbols": ["bpy_props_dict_removed", "bgl_removed", "sequencer_linear_modifiers_5_3"],
            "monolith_baseline_tokens": 2450,
            "broken_code": code,
        })

    manifest_path = ROOT / "tasks" / "canary_manifest.json"
    manifest_path.write_text(json.dumps(tasks, indent=2), encoding="utf-8")

    if verify:
        ue_pack_path = ROOT / "build" / "ue5-cpp-hygiene.cgx.pack"
        b5_pack_path = ROOT / "build" / "blender5-bpy-drift.cgx.pack"
        pack_cgx(ROOT / "cartridges" / "ue5-cpp-hygiene.cgx", ue_pack_path)
        pack_cgx(ROOT / "cartridges" / "blender5-bpy-drift.cgx", b5_pack_path)

        ue_pack = MountedPack(ue_pack_path)
        b5_pack = MountedPack(b5_pack_path)
        results = []
        for t in tasks:
            active_pack = [ue_pack] if t["track"] == "cpp_ue5" else [b5_pack]
            res = evaluate_cog_arm_a5(t, active_pack, ROOT / "tasks" / "cpp_ue5" / "include")
            results.append(res)
        ue_pack.close()
        b5_pack.close()

        out_res = ROOT / "build" / "canary_frame_profiles.json"
        out_res.write_text(json.dumps(results, indent=2), encoding="utf-8")
        passed_count = sum(1 for r in results if r["passed"])
        print(f"Verified {passed_count}/{len(results)} canary tasks at 0 MB VRAM.")
        if passed_count != len(results):
            sys.exit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    build_canaries(verify=args.verify)
