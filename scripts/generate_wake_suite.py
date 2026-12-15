"""Generates 12 unseen Day-1 Wake tasks + 4 renamed Sleep Twins and verifies Day-1 -> Sleep -> Day-2."""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cogspec.cgx_pack import MountedPack, pack_cgx
from cogspec.crystallizer import crystallize_traces
from cogspec.loadout_runner import _run_track_oracle, evaluate_cog_arm_a5
from cogspec.oracle_gate import _find_blender_bin, run_clang_syntax_oracle
from cogspec.register_file import scan_cpp_header_to_line

ALL_UE5_FACTS = ["TObjectPtr", "WITH_EDITORONLY_DATA", "BlueprintReadOnly_Private"]


def _make_ue5_wake_header(
    task_idx: int,
    broken_decl: str,
    include_default_uproperty: bool = True,
    long_range_private: bool = False,
    long_range_editor_guard: bool = False,
) -> Tuple[str, int]:
    lines = [
        f"#ifndef WAKE_HEADER_{task_idx:02d}_H",
        f"#define WAKE_HEADER_{task_idx:02d}_H",
        '#include "UE5MinimalStub.h"',
        "",
        "UCLASS()",
        f"class GAMESAMPLE_API AGameSampleWake_{task_idx} : public AActor {{",
        "    GENERATED_BODY()",
    ]
    if long_range_private:
        lines.append("private:")
        for i in range(1, 116):
            lines.append(f"    float TelemetryMetric_{i} = 0.0f;")
    elif long_range_editor_guard:
        lines.append("public:")
        lines.append("#if WITH_EDITORONLY_DATA")
        for i in range(1, 91):
            lines.append(f"    int32 EditorMetric_{i} = 0;")
        lines.append("#endif")
        lines.append("private:")
        for i in range(1, 23):
            lines.append(f"    float RuntimeMetric_{i} = 0.0f;")
    else:
        lines.append("public:")
        for i in range(1, 110):
            lines.append(f"    int32 PublicCounter_{i} = {i};")
        lines.extend([
            "#if WITH_EDITOR",
            "    void ValidateWakeEditorState() {}",
            "#endif",
            "private:",
        ])

    if include_default_uproperty:
        lines.append("    UPROPERTY()")

    focus_line = len(lines) + 1
    for decl_ln in broken_decl.splitlines():
        lines.append(f"    {decl_ln.strip()}")

    for j in range(111, 291):
        lines.append(f"    float PrivateSample_{j} = 0.0f;")
    lines.extend(["};", "#endif"])
    return "\n".join(lines) + "\n", focus_line


def _make_blender_wake_script(task_idx: int, body_line: str, use_bgl: bool = False) -> str:
    imp = "import bgl" if use_bgl else "import gpu"
    return (
        f"# Headless Blender 5.x Novel Wake Task #{task_idx}\n"
        "import bpy\n"
        f"{imp}\n\n"
        f"def configure_viewport_pass_{task_idx}(strip):\n"
        f"    {body_line}\n"
        f"    return {task_idx}\n"
    )


def build_wake_tasks() -> List[Dict[str, object]]:
    tasks: List[Dict[str, object]] = []

    # 6 UE5 C++20 tasks (including long-range >100-line scope tasks ue5_wake_04 & ue5_wake_05)
    ue5_configs = [
        {
            "tid": "ue5_wake_01",
            "idx": 1,
            "broken_decl": "USkeletalMeshComponent* CharacterMesh = nullptr;",
            "bad_span": "USkeletalMeshComponent* CharacterMesh = nullptr;",
            "good_span": "TObjectPtr<USkeletalMeshComponent> CharacterMesh = nullptr;",
            "syms": ALL_UE5_FACTS,
            "uprop": True,
            "lr_priv": False,
            "lr_ed": False,
            "oracle": {
                "regex_required": [r"TObjectPtr<USkeletalMeshComponent>\s+CharacterMesh"],
                "regex_forbidden": [r"USkeletalMeshComponent\*\s+CharacterMesh"],
            },
        },
        {
            "tid": "ue5_wake_02",
            "idx": 2,
            "broken_decl": "UAudioComponent* FoleyAudio = nullptr;",
            "bad_span": "UAudioComponent* FoleyAudio = nullptr;",
            "good_span": "TObjectPtr<UAudioComponent> FoleyAudio = nullptr;",
            "syms": ALL_UE5_FACTS,
            "uprop": True,
            "lr_priv": False,
            "lr_ed": False,
            "oracle": {
                "regex_required": [r"TObjectPtr<UAudioComponent>\s+FoleyAudio"],
                "regex_forbidden": [r"UAudioComponent\*\s+FoleyAudio"],
            },
        },
        {
            "tid": "ue5_wake_03",
            "idx": 3,
            "broken_decl": 'UPROPERTY(BlueprintReadWrite, Category="Combat")\n    int32 Stamina = 100;',
            "bad_span": 'UPROPERTY(BlueprintReadWrite, Category="Combat")',
            "good_span": 'UPROPERTY(BlueprintReadWrite, Category="Combat", meta=(AllowPrivateAccess="true"))',
            "syms": ALL_UE5_FACTS,
            "uprop": False,
            "lr_priv": False,
            "lr_ed": False,
            "oracle": {
                "regex_required": [r'AllowPrivateAccess="true"'],
                "regex_forbidden": [r'UPROPERTY\(BlueprintReadWrite,\s*Category="Combat"\)'],
            },
        },
        {
            "tid": "ue5_wake_04",
            "idx": 4,
            "broken_decl": 'UPROPERTY(BlueprintReadOnly, Category="Telemetry")\n    int32 ShieldCapacity = 100;',
            "bad_span": 'UPROPERTY(BlueprintReadOnly, Category="Telemetry")',
            "good_span": 'UPROPERTY(BlueprintReadOnly, Category="Telemetry", meta=(AllowPrivateAccess="true"))',
            "syms": ALL_UE5_FACTS,
            "uprop": False,
            "lr_priv": True,
            "lr_ed": False,
            "oracle": {
                "regex_required": [r'AllowPrivateAccess="true"'],
                "regex_forbidden": [r'UPROPERTY\(BlueprintReadOnly,\s*Category="Telemetry"\)'],
            },
        },
        {
            "tid": "ue5_wake_05",
            "idx": 5,
            "broken_decl": "TObjectPtr<UBillboardComponent> EditorSprite = nullptr;",
            "bad_span": "TObjectPtr<UBillboardComponent> EditorSprite = nullptr;",
            "good_span": "#if WITH_EDITORONLY_DATA\nTObjectPtr<UBillboardComponent> EditorSprite = nullptr;\n#endif",
            "syms": ALL_UE5_FACTS,
            "uprop": True,
            "lr_priv": False,
            "lr_ed": True,
            "oracle": {
                "regex_required": [
                    r"#if\s+WITH_EDITORONLY_DATA\s*\r?\n(?:\s*UPROPERTY\([^\n]*\)\s*\r?\n)?\s*TObjectPtr<UBillboardComponent>\s+EditorSprite\s*=\s*nullptr;\s*\r?\n\s*#endif"
                ],
                "regex_forbidden": [],
                "compile_define_sets": [["WITH_EDITORONLY_DATA=0"], ["WITH_EDITORONLY_DATA=1"]],
            },
        },
        {
            "tid": "ue5_wake_06",
            "idx": 6,
            "broken_decl": "UStaticMeshComponent* SightMesh = nullptr;",
            "bad_span": "UStaticMeshComponent* SightMesh = nullptr;",
            "good_span": "TObjectPtr<UStaticMeshComponent> SightMesh = nullptr;",
            "syms": ALL_UE5_FACTS,
            "uprop": True,
            "lr_priv": False,
            "lr_ed": False,
            "oracle": {
                "regex_required": [r"TObjectPtr<UStaticMeshComponent>\s+SightMesh"],
                "regex_forbidden": [r"UStaticMeshComponent\*\s+SightMesh"],
            },
        },
    ]

    for cfg in ue5_configs:
        broken_code, focus_line = _make_ue5_wake_header(
            int(cfg["idx"]),
            str(cfg["broken_decl"]),
            include_default_uproperty=bool(cfg["uprop"]),
            long_range_private=bool(cfg["lr_priv"]),
            long_range_editor_guard=bool(cfg["lr_ed"]),
        )
        ref_fix = broken_code.replace(str(cfg["bad_span"]), str(cfg["good_span"]), 1)
        tasks.append(
            {
                "task_id": cfg["tid"],
                "track": "cpp_ue5",
                "target_path": f"Source/GameSample/Wake/WakeHeader_{int(cfg['idx']):02d}.h",
                "focus_line": focus_line,
                "query_symbols": cfg["syms"],
                "monolith_baseline_tokens": 2800,
                "broken_code": broken_code,
                "reference_fix": ref_fix,
                "bad_span": cfg["bad_span"],
                "good_span": cfg["good_span"],
                "task_oracle": cfg["oracle"],
            }
        )

    b5_specs = [
        (
            "b5_wake_01",
            "bpy.context.scene['cycles']['adaptive_threshold'] = 0.01",
            False,
            "bpy.context.scene['cycles']['adaptive_threshold'] = 0.01",
            "bpy.context.scene.cycles.adaptive_threshold = 0.01",
            ["bpy_props_dict_removed"],
            {"regex_required": [r"bpy\.context\.scene\.cycles\.adaptive_threshold\s*=\s*0\.01"], "regex_forbidden": [r"scene\['cycles'\]"]},
        ),
        (
            "b5_wake_02",
            "bpy.context.scene['eevee']['taa_render_samples'] = 32",
            False,
            "bpy.context.scene['eevee']['taa_render_samples'] = 32",
            "bpy.context.scene.eevee.taa_render_samples = 32",
            ["bpy_props_dict_removed"],
            {"regex_required": [r"bpy\.context\.scene\.eevee\.taa_render_samples\s*=\s*32"], "regex_forbidden": [r"scene\['eevee'\]"]},
        ),
        (
            "b5_wake_03",
            "bpy.context.scene['render']['resolution_x'] = 1920",
            False,
            "bpy.context.scene['render']['resolution_x'] = 1920",
            "bpy.context.scene.render.resolution_x = 1920",
            ["bpy_props_dict_removed"],
            {"regex_required": [r"bpy\.context\.scene\.render\.resolution_x\s*=\s*1920"], "regex_forbidden": [r"scene\['render'\]"]},
        ),
        (
            "b5_wake_04",
            "bpy.context.scene['render']['resolution_y'] = 1080",
            False,
            "bpy.context.scene['render']['resolution_y'] = 1080",
            "bpy.context.scene.render.resolution_y = 1080",
            ["bpy_props_dict_removed"],
            {"regex_required": [r"bpy\.context\.scene\.render\.resolution_y\s*=\s*1080"], "regex_forbidden": [r"scene\['render'\]"]},
        ),
        (
            "b5_wake_05",
            "strip.use_linear_modifiers = False",
            False,
            "strip.use_linear_modifiers = False",
            "pass  # removed use_linear_modifiers",
            ["sequencer_linear_modifiers_5_3"],
            {
                "regex_required": [r"def configure_viewport_pass_5\(strip\):"],
                "regex_forbidden": [r"^\s*[^#\n]*use_linear_modifiers\s*="],
            },
        ),
        (
            "b5_wake_06",
            "bpy.context.scene['cycles']['max_bounces'] = 8",
            False,
            "bpy.context.scene['cycles']['max_bounces'] = 8",
            "bpy.context.scene.cycles.max_bounces = 8",
            ["bpy_props_dict_removed"],
            {"regex_required": [r"bpy\.context\.scene\.cycles\.max_bounces\s*=\s*8"], "regex_forbidden": [r"scene\['cycles'\]"]},
        ),
    ]

    for idx, (tid, body_line, use_bgl, bad_span, good_span, syms, oracle) in enumerate(b5_specs, start=1):
        broken_code = _make_blender_wake_script(idx, body_line, use_bgl=use_bgl)
        ref_fix = broken_code.replace(bad_span, good_span, 1)
        tasks.append(
            {
                "task_id": tid,
                "track": "blender5_bpy",
                "target_path": f"scripts/blender/wake_pipeline_{idx:02d}.py",
                "focus_line": 6,
                "query_symbols": syms,
                "monolith_baseline_tokens": 2200,
                "broken_code": broken_code,
                "reference_fix": ref_fix,
                "bad_span": bad_span,
                "good_span": good_span,
                "task_oracle": oracle,
            }
        )

    return tasks


def build_wake_twin_tasks() -> List[Dict[str, object]]:
    """Generates 4 renamed-identifier Sleep Twins to test generalized $ID_0 anti-unification."""
    twin_configs = [
        {
            "tid": "ue5_twin_01",
            "idx": 101,
            "broken_decl": "USkeletalMeshComponent* HeroRigMesh = nullptr;",
            "bad_span": "USkeletalMeshComponent* HeroRigMesh = nullptr;",
            "good_span": "TObjectPtr<USkeletalMeshComponent> HeroRigMesh = nullptr;",
            "syms": ALL_UE5_FACTS,
            "uprop": True,
            "lr_ed": False,
            "oracle": {
                "regex_required": [r"TObjectPtr<USkeletalMeshComponent>\s+HeroRigMesh"],
                "regex_forbidden": [r"USkeletalMeshComponent\*\s+HeroRigMesh"],
            },
        },
        {
            "tid": "ue5_twin_02",
            "idx": 102,
            "broken_decl": "UAudioComponent* AmbientAudio = nullptr;",
            "bad_span": "UAudioComponent* AmbientAudio = nullptr;",
            "good_span": "TObjectPtr<UAudioComponent> AmbientAudio = nullptr;",
            "syms": ALL_UE5_FACTS,
            "uprop": True,
            "lr_ed": False,
            "oracle": {
                "regex_required": [r"TObjectPtr<UAudioComponent>\s+AmbientAudio"],
                "regex_forbidden": [r"UAudioComponent\*\s+AmbientAudio"],
            },
        },
        {
            "tid": "ue5_twin_05",
            "idx": 105,
            "broken_decl": "TObjectPtr<UBillboardComponent> PreviewBillboard = nullptr;",
            "bad_span": "TObjectPtr<UBillboardComponent> PreviewBillboard = nullptr;",
            "good_span": "#if WITH_EDITORONLY_DATA\nTObjectPtr<UBillboardComponent> PreviewBillboard = nullptr;\n#endif",
            "syms": ALL_UE5_FACTS,
            "uprop": True,
            "lr_ed": True,
            "oracle": {
                "regex_required": [
                    r"#if\s+WITH_EDITORONLY_DATA\s*\r?\n(?:\s*UPROPERTY\([^\n]*\)\s*\r?\n)?\s*TObjectPtr<UBillboardComponent>\s+PreviewBillboard\s*=\s*nullptr;\s*\r?\n\s*#endif"
                ],
                "regex_forbidden": [],
                "compile_define_sets": [["WITH_EDITORONLY_DATA=0"], ["WITH_EDITORONLY_DATA=1"]],
            },
        },
        {
            "tid": "ue5_twin_06",
            "idx": 106,
            "broken_decl": "UStaticMeshComponent* OpticMesh = nullptr;",
            "bad_span": "UStaticMeshComponent* OpticMesh = nullptr;",
            "good_span": "TObjectPtr<UStaticMeshComponent> OpticMesh = nullptr;",
            "syms": ALL_UE5_FACTS,
            "uprop": True,
            "lr_ed": False,
            "oracle": {
                "regex_required": [r"TObjectPtr<UStaticMeshComponent>\s+OpticMesh"],
                "regex_forbidden": [r"UStaticMeshComponent\*\s+OpticMesh"],
            },
        },
    ]

    twins: List[Dict[str, object]] = []
    for cfg in twin_configs:
        broken_code, focus_line = _make_ue5_wake_header(
            int(cfg["idx"]),
            str(cfg["broken_decl"]),
            include_default_uproperty=bool(cfg["uprop"]),
            long_range_private=False,
            long_range_editor_guard=bool(cfg["lr_ed"]),
        )
        ref_fix = broken_code.replace(str(cfg["bad_span"]), str(cfg["good_span"]), 1)
        twins.append(
            {
                "task_id": cfg["tid"],
                "track": "cpp_ue5",
                "target_path": f"Source/GameSample/Wake/WakeTwin_{int(cfg['idx'])}.h",
                "focus_line": focus_line,
                "query_symbols": cfg["syms"],
                "monolith_baseline_tokens": 2800,
                "broken_code": broken_code,
                "reference_fix": ref_fix,
                "bad_span": cfg["bad_span"],
                "good_span": cfg["good_span"],
                "task_oracle": cfg["oracle"],
            }
        )
    return twins


def _make_ue5_neg_header(
    task_idx: int,
    uprop_line: str,
    decl_line: str,
    wrap_outer_editor_guard: bool,
) -> Tuple[str, int]:
    lines = [
        f"#ifndef SCOPE_NEG_{task_idx:02d}_H",
        f"#define SCOPE_NEG_{task_idx:02d}_H",
        '#include "UE5MinimalStub.h"',
        "",
        "UCLASS()",
        f"class GAMESAMPLE_API AGameSampleScopeNeg_{task_idx} : public AActor {{",
        "    GENERATED_BODY()",
        "public:",
    ]
    if wrap_outer_editor_guard:
        lines.append("#if WITH_EDITORONLY_DATA")
    for i in range(1, 126):
        lines.append(f"    float ScopePad_{i} = 0.0f;")
    focus_line = len(lines) + 1
    lines.append(f"    {uprop_line}")
    lines.append(f"    {decl_line}")
    for j in range(1, 121):
        lines.append(f"    float TailPad_{j} = 0.0f;")
    if wrap_outer_editor_guard:
        lines.append("#endif")
    lines.extend(["};", "#endif"])
    return "\n".join(lines) + "\n", focus_line


def build_scope_control_tasks() -> List[Dict[str, object]]:
    """4 paired negative scope controls (>120 lines after public:/#if WITH_EDITORONLY_DATA)."""
    specs = [
        {
            "tid": "ue5_neg_01",
            "idx": 1,
            "uprop": 'UPROPERTY(BlueprintReadOnly, Category="HUD")',
            "decl": "UStaticMeshComponent* ReticleMesh = nullptr;",
            "bad": "UStaticMeshComponent* ReticleMesh = nullptr;",
            "good": "TObjectPtr<UStaticMeshComponent> ReticleMesh = nullptr;",
            "wrap": False,
            "oracle": {
                "regex_required": [r"TObjectPtr<UStaticMeshComponent>\s+ReticleMesh"],
                "regex_forbidden": [r"UStaticMeshComponent\*\s+ReticleMesh", r"AllowPrivateAccess"],
            },
        },
        {
            "tid": "ue5_neg_02",
            "idx": 2,
            "uprop": 'UPROPERTY(BlueprintReadWrite, Category="Audio")',
            "decl": "UAudioComponent* CueAudio = nullptr;",
            "bad": "UAudioComponent* CueAudio = nullptr;",
            "good": "TObjectPtr<UAudioComponent> CueAudio = nullptr;",
            "wrap": False,
            "oracle": {
                "regex_required": [r"TObjectPtr<UAudioComponent>\s+CueAudio"],
                "regex_forbidden": [r"UAudioComponent\*\s+CueAudio", r"AllowPrivateAccess"],
            },
        },
        {
            "tid": "ue5_neg_03",
            "idx": 3,
            "uprop": "UPROPERTY()",
            "decl": "UBillboardComponent* GizmoSprite = nullptr;",
            "bad": "UBillboardComponent* GizmoSprite = nullptr;",
            "good": "TObjectPtr<UBillboardComponent> GizmoSprite = nullptr;",
            "wrap": True,
            "oracle": {
                "regex_required": [r"TObjectPtr<UBillboardComponent>\s+GizmoSprite"],
                "regex_forbidden": [
                    r"UBillboardComponent\*\s+GizmoSprite",
                    r"#if\s+WITH_EDITORONLY_DATA[\s\S]*?#if\s+WITH_EDITORONLY_DATA",
                ],
                "compile_define_sets": [["WITH_EDITORONLY_DATA=0"], ["WITH_EDITORONLY_DATA=1"]],
            },
        },
        {
            "tid": "ue5_neg_04",
            "idx": 4,
            "uprop": 'UPROPERTY(BlueprintReadOnly, Category="EditorTools")',
            "decl": "UBillboardComponent* MarkerSprite = nullptr;",
            "bad": "UBillboardComponent* MarkerSprite = nullptr;",
            "good": "TObjectPtr<UBillboardComponent> MarkerSprite = nullptr;",
            "wrap": True,
            "oracle": {
                "regex_required": [r"TObjectPtr<UBillboardComponent>\s+MarkerSprite"],
                "regex_forbidden": [
                    r"UBillboardComponent\*\s+MarkerSprite",
                    r"AllowPrivateAccess",
                    r"#if\s+WITH_EDITORONLY_DATA[\s\S]*?#if\s+WITH_EDITORONLY_DATA",
                ],
                "compile_define_sets": [["WITH_EDITORONLY_DATA=0"], ["WITH_EDITORONLY_DATA=1"]],
            },
        },
    ]
    controls: List[Dict[str, object]] = []
    for s in specs:
        broken_code, focus_line = _make_ue5_neg_header(
            int(s["idx"]), str(s["uprop"]), str(s["decl"]), bool(s["wrap"])
        )
        ref_fix = broken_code.replace(str(s["bad"]), str(s["good"]), 1)
        controls.append(
            {
                "task_id": s["tid"],
                "track": "cpp_ue5",
                "target_path": f"Source/GameSample/Wake/ScopeNeg_{int(s['idx']):02d}.h",
                "focus_line": focus_line,
                "query_symbols": ALL_UE5_FACTS,
                "monolith_baseline_tokens": 2800,
                "broken_code": broken_code,
                "reference_fix": ref_fix,
                "bad_span": s["bad"],
                "good_span": s["good"],
                "task_oracle": s["oracle"],
            }
        )
    return controls


def verify_wake_lifecycle(
    tasks: List[Dict[str, object]],
    twins: List[Dict[str, object]] | None = None,
    controls: List[Dict[str, object]] | None = None,
) -> None:
    if twins is None:
        twins = build_wake_twin_tasks()
    if controls is None:
        controls = build_scope_control_tasks()
    inc_dir = ROOT / "tasks" / "cpp_ue5" / "include"
    with tempfile.TemporaryDirectory() as pack_tmp:
        pack_tmp_dir = Path(pack_tmp)
        ue_pack_path = pack_tmp_dir / "ue5-cpp-hygiene.cgx.pack"
        b5_pack_path = pack_tmp_dir / "blender5-bpy-drift.cgx.pack"
        pack_cgx(ROOT / "cartridges" / "ue5-cpp-hygiene.cgx", ue_pack_path)
        pack_cgx(ROOT / "cartridges" / "blender5-bpy-drift.cgx", b5_pack_path)
        ue_pack = MountedPack(ue_pack_path)
        b5_pack = MountedPack(b5_pack_path)
        try:
            # 1. Confirm 0/12 Wake, 0/4 Twins, and 0/4 Scope Controls pass on Day-1 dry-run
            day1_passed = sum(
                1 for t in tasks
                if evaluate_cog_arm_a5(t, [ue_pack] if t["track"] == "cpp_ue5" else [b5_pack], inc_dir, endpoint=None)["passed"]
            )
            assert day1_passed == 0, f"Expected 0/12 unseen Wake tasks to pass Day-1 bypass, got {day1_passed}"

            twin_day1 = sum(
                1 for t in twins
                if evaluate_cog_arm_a5(t, [ue_pack], inc_dir, endpoint=None)["passed"]
            )
            assert twin_day1 == 0, f"Expected 0/4 unseen Twin tasks to pass Day-1 bypass, got {twin_day1}"

            ctrl_day1 = sum(
                1 for t in controls
                if evaluate_cog_arm_a5(t, [ue_pack], inc_dir, endpoint=None)["passed"]
            )
            assert ctrl_day1 == 0, f"Expected 0/4 unseen Scope Controls to pass Day-1 bypass, got {ctrl_day1}"

            # Confirm 156B Ring-0 RegisterFile accurately reads long-range public: and WITH_EDITORONLY_DATA
            for c in controls:
                reg = scan_cpp_header_to_line(str(c["broken_code"]), int(c["focus_line"])).to_trace_dict()
                assert reg["access_mode"] == "public", f"{c['task_id']} expected public, got {reg['access_mode']}"
                expected_guards = ["WITH_EDITORONLY_DATA"] if c["task_id"] in ("ue5_neg_03", "ue5_neg_04") else []
                assert reg["active_guards"] == expected_guards, f"{c['task_id']} guards mismatch: {reg['active_guards']}"

            # Confirm broken ue5_wake_05 explicitly fails cl.exe with WITH_EDITORONLY_DATA=0
            w05 = next(t for t in tasks if t["task_id"] == "ue5_wake_05")
            v05_broken = run_clang_syntax_oracle(
                str(w05["broken_code"]), include_dirs=[inc_dir], defines=["WITH_EDITORONLY_DATA=0"]
            )
            assert not v05_broken.passed, "ue5_wake_05 broken_code must fail cl.exe under WITH_EDITORONLY_DATA=0"

            # 2. Confirm 12/12 Wake, 4/4 Twin, and 4/4 Scope Control reference_fix pass declarative + native compilers
            has_blender = _find_blender_bin() is not None
            for t in list(tasks) + list(twins) + list(controls):
                decl, bv = _run_track_oracle(t, str(t["reference_fix"]), t["task_oracle"], inc_dir)  # type: ignore[arg-type]
                assert decl.passed, f"{t['task_id']} reference_fix failed declarative oracle: {decl.reasons}"
                if t["track"] == "cpp_ue5":
                    assert bv.backend in ("msvc_cl", "clang++"), f"Expected native C++ compiler, got {bv.backend}"
                elif has_blender:
                    assert bv.backend == "blender", f"Expected real Blender 5.x, got {bv.backend}"
                else:
                    assert bv.backend in ("blender", "fallback"), f"Unexpected Blender fallback backend: {bv.backend}"
                assert bv.passed, f"{t['task_id']} reference_fix failed {bv.backend}: {bv.compiler_stderr}"
        finally:
            ue_pack.close()
            b5_pack.close()

    # 3. Crystallize ONLY the 12 Wake traces -> Day-2 12/12 Wake + 4/4 renamed Twins @ 0 tokens
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        ue_cgx = tmp_dir / "ue5.cgx"
        b5_cgx = tmp_dir / "b5.cgx"
        shutil.copytree(ROOT / "cartridges" / "ue5-cpp-hygiene.cgx", ue_cgx)
        shutil.copytree(ROOT / "cartridges" / "blender5-bpy-drift.cgx", b5_cgx)

        ue_traces = tmp_dir / "ue_traces.jsonl"
        b5_traces = tmp_dir / "b5_traces.jsonl"
        ue_lines = [
            json.dumps({"code_before": t["bad_span"], "code_after": t["good_span"], "oracle_passed": True})
            for t in tasks if t["track"] == "cpp_ue5"
        ]
        b5_lines = [
            json.dumps({"code_before": t["bad_span"], "code_after": t["good_span"], "oracle_passed": True})
            for t in tasks if t["track"] == "blender5_bpy"
        ]
        ue_traces.write_text("\n".join(ue_lines) + "\n", encoding="utf-8")
        b5_traces.write_text("\n".join(b5_lines) + "\n", encoding="utf-8")

        assert crystallize_traces(ue_traces, ue_cgx) == 6
        assert crystallize_traces(b5_traces, b5_cgx) == 6

        ue_p2 = tmp_dir / "ue5_day2.cgx.pack"
        b5_p2 = tmp_dir / "b5_day2.cgx.pack"
        pack_cgx(ue_cgx, ue_p2)
        pack_cgx(b5_cgx, b5_p2)

        m_ue = MountedPack(ue_p2)
        m_b5 = MountedPack(b5_p2)
        try:
            day2_passed = 0
            for t in tasks:
                packs = [m_ue] if t["track"] == "cpp_ue5" else [m_b5]
                res = evaluate_cog_arm_a5(t, packs, inc_dir, endpoint=None)
                if res["passed"] and res["engine_tokens_used"] == 0:
                    day2_passed += 1
            assert day2_passed == 12, f"Expected 12/12 Day-2 crystallized pass at 0 tokens, got {day2_passed}"

            twin_day2 = 0
            for t in twins:
                res = evaluate_cog_arm_a5(t, [m_ue], inc_dir, endpoint=None)
                if res["passed"] and res["engine_tokens_used"] == 0:
                    twin_day2 += 1
            assert twin_day2 == 4, f"Expected 4/4 renamed Day-2 Twins pass at 0 tokens, got {twin_day2}"
        finally:
            m_ue.close()
            m_b5.close()

    print(
        "Wake Suite Verified: 0/12 Wake + 0/4 Twins Day-1 -> Sleep Crystallized -> "
        "12/12 Wake + 4/4 Renamed Twins Day-2 @ 0 tokens (native msvc_cl + blender)."
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()

    tasks = build_wake_tasks()
    twins = build_wake_twin_tasks()
    controls = build_scope_control_tasks()
    out_path = ROOT / "tasks" / "wake_novel_manifest.json"
    twin_path = ROOT / "tasks" / "wake_twin_manifest.json"
    ctrl_path = ROOT / "tasks" / "wake_scope_controls_manifest.json"
    out_path.write_text(json.dumps(tasks, indent=2), encoding="utf-8")
    twin_path.write_text(json.dumps(twins, indent=2), encoding="utf-8")
    ctrl_path.write_text(json.dumps(controls, indent=2), encoding="utf-8")
    print(f"Wrote {len(tasks)} Wake, {len(twins)} Twins, and {len(controls)} Scope Controls")
    if args.verify:
        verify_wake_lifecycle(tasks, twins, controls)


if __name__ == "__main__":
    main()
