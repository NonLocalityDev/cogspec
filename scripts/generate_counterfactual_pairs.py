"""Generates 4 byte-identical +-16 counterfactual pairs (8 tasks) isolating 156B RegisterFile causation."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cogspec.cgx_pack import LoadoutMemoryBus, MountedPack
from cogspec.loadout_runner import (
    _build_scoped_patch_prompt,
    _extract_focus_window,
    _extract_lod1_skeleton,
    _run_track_oracle,
    evaluate_cog_arm_a5,
)
from cogspec.oracle_gate import run_clang_syntax_oracle
from cogspec.register_file import scan_cpp_header_to_line

ALL_UE5_FACTS = ["TObjectPtr", "WITH_EDITORONLY_DATA", "BlueprintReadOnly_Private"]


def _make_access_pair_header(
    guard_macro: str,
    class_name: str,
    access_kw: str,
    uprop_line: str,
    decl_line: str,
) -> Tuple[str, int]:
    lines = [
        f"#ifndef {guard_macro}",
        f"#define {guard_macro}",
        '#include "UE5MinimalStub.h"',
        "",
        "UCLASS()",
        f"class GAMESAMPLE_API {class_name} : public AActor {{",
        "    GENERATED_BODY()",
        f"{access_kw}:",
    ]
    for i in range(1, 126):
        lines.append(f"    float ScopePad_{i} = 0.0f;")
    focus_line = len(lines) + 1
    lines.append(f"    {uprop_line}")
    lines.append(f"    {decl_line}")
    for j in range(1, 121):
        lines.append(f"    float TailPad_{j} = 0.0f;")
    lines.extend(["};", "#endif"])
    return "\n".join(lines) + "\n", focus_line


def _make_guard_pair_header(
    guard_macro: str,
    class_name: str,
    already_guarded: bool,
    decl_line: str,
) -> Tuple[str, int]:
    lines = [
        f"#ifndef {guard_macro}",
        f"#define {guard_macro}",
        '#include "UE5MinimalStub.h"',
        "",
        "UCLASS()",
        f"class GAMESAMPLE_API {class_name} : public AActor {{",
        "    GENERATED_BODY()",
        "public:",
        "#if WITH_EDITORONLY_DATA",
        "    int32 EarlyEditorFlag = 0;",
    ]
    if already_guarded:
        lines.append("    float ScopePad_1 = 0.0f;")
    else:
        lines.append("#endif")
    for i in range(2, 126):
        lines.append(f"    float ScopePad_{i} = 0.0f;")
    focus_line = len(lines) + 1
    lines.append("    UPROPERTY()")
    lines.append(f"    {decl_line}")
    for j in range(1, 121):
        lines.append(f"    float TailPad_{j} = 0.0f;")
    if already_guarded:
        lines.append("#endif")
    lines.extend(["};", "#endif"])
    return "\n".join(lines) + "\n", focus_line


def build_counterfactual_tasks() -> List[Dict[str, object]]:
    tasks: List[Dict[str, object]] = []

    access_pairs = [
        {
            "prefix": "cf_a1",
            "guard": "CF_SCOPE_A1_H",
            "cls": "AGameSampleScopeA1",
            "uprop": 'UPROPERTY(BlueprintReadOnly, Category="HUD")',
            "uprop_good": 'UPROPERTY(BlueprintReadOnly, Category="HUD", meta=(AllowPrivateAccess="true"))',
            "decl_bad": "UStaticMeshComponent* ReticleMesh = nullptr;",
            "decl_good": "TObjectPtr<UStaticMeshComponent> ReticleMesh = nullptr;",
            "req_ptr": r"TObjectPtr<UStaticMeshComponent>\s+ReticleMesh",
            "forb_ptr": r"UStaticMeshComponent\*\s+ReticleMesh",
        },
        {
            "prefix": "cf_a2",
            "guard": "CF_SCOPE_A2_H",
            "cls": "AGameSampleScopeA2",
            "uprop": 'UPROPERTY(BlueprintReadWrite, Category="Audio")',
            "uprop_good": 'UPROPERTY(BlueprintReadWrite, Category="Audio", meta=(AllowPrivateAccess="true"))',
            "decl_bad": "UAudioComponent* CueAudio = nullptr;",
            "decl_good": "TObjectPtr<UAudioComponent> CueAudio = nullptr;",
            "req_ptr": r"TObjectPtr<UAudioComponent>\s+CueAudio",
            "forb_ptr": r"UAudioComponent\*\s+CueAudio",
        },
    ]

    for idx, p in enumerate(access_pairs, start=1):
        for kind, access_kw in (("pos", "private"), ("neg", "public")):
            broken, focus = _make_access_pair_header(
                str(p["guard"]), str(p["cls"]), access_kw, str(p["uprop"]), str(p["decl_bad"])
            )
            bad_block = f"    {p['uprop']}\n    {p['decl_bad']}"
            if kind == "pos":
                good_block = f"    {p['uprop_good']}\n    {p['decl_good']}"
                oracle = {
                    "regex_required": [p["req_ptr"], r'AllowPrivateAccess="true"'],
                    "regex_forbidden": [p["forb_ptr"]],
                }
            else:
                good_block = f"    {p['uprop']}\n    {p['decl_good']}"
                oracle = {
                    "regex_required": [p["req_ptr"]],
                    "regex_forbidden": [p["forb_ptr"], r"AllowPrivateAccess"],
                }
            tasks.append(
                {
                    "task_id": f"{p['prefix']}_{kind}",
                    "pair_id": p["prefix"],
                    "pair_polarity": kind,
                    "track": "cpp_ue5",
                    "target_path": f"Source/GameSample/Wake/CF_A{idx}.h",
                    "focus_line": focus,
                    "query_symbols": ALL_UE5_FACTS,
                    "monolith_baseline_tokens": 2800,
                    "broken_code": broken,
                    "reference_fix": broken.replace(bad_block, good_block, 1),
                    "bad_span": bad_block.strip(),
                    "good_span": good_block.strip(),
                    "task_oracle": oracle,
                }
            )

    guard_pairs = [
        {
            "prefix": "cf_b1",
            "guard": "CF_SCOPE_B1_H",
            "cls": "AGameSampleScopeB1",
            "name": "GizmoSprite",
            "decl_bad": "UBillboardComponent* GizmoSprite = nullptr;",
            "decl_good": "TObjectPtr<UBillboardComponent> GizmoSprite = nullptr;",
        },
        {
            "prefix": "cf_b2",
            "guard": "CF_SCOPE_B2_H",
            "cls": "AGameSampleScopeB2",
            "name": "PreviewSprite",
            "decl_bad": "UBillboardComponent* PreviewSprite = nullptr;",
            "decl_good": "TObjectPtr<UBillboardComponent> PreviewSprite = nullptr;",
        },
    ]

    for idx, p in enumerate(guard_pairs, start=1):
        for kind, already_guarded in (("pos", False), ("neg", True)):
            broken, focus = _make_guard_pair_header(
                str(p["guard"]), str(p["cls"]), already_guarded, str(p["decl_bad"])
            )
            bad_block = f"    UPROPERTY()\n    {p['decl_bad']}"
            if kind == "pos":
                good_block = f"#if WITH_EDITORONLY_DATA\n    UPROPERTY()\n    {p['decl_good']}\n#endif"
                oracle = {
                    "regex_required": [
                        rf"#if\s+WITH_EDITORONLY_DATA\s*\r?\n(?:\s*UPROPERTY\([^\n]*\)\s*\r?\n)?\s*TObjectPtr<UBillboardComponent>\s+{p['name']}\s*=\s*nullptr;\s*\r?\n\s*#endif"
                    ],
                    "regex_forbidden": [rf"UBillboardComponent\*\s+{p['name']}"],
                    "compile_define_sets": [["WITH_EDITORONLY_DATA=0"], ["WITH_EDITORONLY_DATA=1"]],
                }
            else:
                good_block = f"    UPROPERTY()\n    {p['decl_good']}"
                oracle = {
                    "regex_required": [rf"TObjectPtr<UBillboardComponent>\s+{p['name']}"],
                    "regex_forbidden": [
                        rf"UBillboardComponent\*\s+{p['name']}",
                        r"#if\s+WITH_EDITORONLY_DATA[\s\S]*?#if\s+WITH_EDITORONLY_DATA",
                    ],
                    "compile_define_sets": [["WITH_EDITORONLY_DATA=0"], ["WITH_EDITORONLY_DATA=1"]],
                }
            tasks.append(
                {
                    "task_id": f"{p['prefix']}_{kind}",
                    "pair_id": p["prefix"],
                    "pair_polarity": kind,
                    "track": "cpp_ue5",
                    "target_path": f"Source/GameSample/Wake/CF_B{idx}.h",
                    "focus_line": focus,
                    "query_symbols": ALL_UE5_FACTS,
                    "monolith_baseline_tokens": 2800,
                    "broken_code": broken,
                    "reference_fix": broken.replace(bad_block, good_block, 1),
                    "bad_span": bad_block.strip(),
                    "good_span": good_block.strip(),
                    "task_oracle": oracle,
                }
            )

    return tasks


def verify_counterfactual_pairs(tasks: List[Dict[str, object]]) -> None:
    inc_dir = ROOT / "tasks" / "cpp_ue5" / "include"
    ue_pack = MountedPack(ROOT / "build" / "ue5-cpp-hygiene.cgx.pack")
    try:
        bus = LoadoutMemoryBus([ue_pack])
        ram_facts = [hit for sym in ALL_UE5_FACTS if (hit := bus.lookup(sym))]
        facts_str = "\n".join(f"- {f['symbol']}: {f['typed_value']}" for f in ram_facts)

        by_pair: Dict[str, Dict[str, Dict[str, object]]] = {}
        for t in tasks:
            by_pair.setdefault(str(t["pair_id"]), {})[str(t["pair_polarity"])] = t

        assert len(by_pair) == 4
        for pid, pair in by_pair.items():
            pos, neg = pair["pos"], pair["neg"]
            assert pos["focus_line"] == neg["focus_line"], f"{pid} focus_line mismatch"
            fline = int(pos["focus_line"])
            pos_code, neg_code = str(pos["broken_code"]), str(neg["broken_code"])

            assert _extract_lod1_skeleton(pos_code, fline) == _extract_lod1_skeleton(neg_code, fline)
            pos_win, pos_ft = _extract_focus_window(pos_code, fline, radius=16)
            neg_win, neg_ft = _extract_focus_window(neg_code, fline, radius=16)
            assert pos_win == neg_win, f"{pid} +-16 FocusWindow not byte-identical"
            assert pos_ft == neg_ft, f"{pid} FocusLine text mismatch"

            lod1 = _extract_lod1_skeleton(pos_code, fline)
            prompt_a4_pos = _build_scoped_patch_prompt(lod1, fline, pos_ft, pos_win, facts_str, reg_str=None)
            prompt_a4_neg = _build_scoped_patch_prompt(lod1, fline, neg_ft, neg_win, facts_str, reg_str=None)
            assert prompt_a4_pos == prompt_a4_neg, f"{pid} A4 prompt not 100% byte-identical!"

            reg_pos = scan_cpp_header_to_line(pos_code, fline).to_trace_dict()
            reg_neg = scan_cpp_header_to_line(neg_code, fline).to_trace_dict()
            if pid.startswith("cf_a"):
                assert reg_pos["access_mode"] == "private" and reg_neg["access_mode"] == "public"
            else:
                assert reg_pos["active_guards"] == [] and reg_neg["active_guards"] == ["WITH_EDITORONLY_DATA"]
                assert reg_pos["editoronly_data_scope"] == "UNGUARDED_SHIPPING_RUNTIME"
                assert reg_neg["editoronly_data_scope"] == "ALREADY_INSIDE_WITH_EDITORONLY_DATA"

        day1_pass = sum(1 for t in tasks if evaluate_cog_arm_a5(t, [ue_pack], inc_dir, endpoint=None)["passed"])
        assert day1_pass == 0, f"Expected 0/8 Day-1 bypass, got {day1_pass}"

        for t in tasks:
            decl, bv = _run_track_oracle(t, str(t["reference_fix"]), t["task_oracle"], inc_dir)  # type: ignore[arg-type]
            assert decl.passed, f"{t['task_id']} ref_fix failed decl: {decl.reasons}"
            assert bv.passed, f"{t['task_id']} ref_fix failed {bv.backend}: {bv.compiler_stderr}"
            if t["task_id"] in ("cf_b1_pos", "cf_b2_pos"):
                v_fail = run_clang_syntax_oracle(
                    str(t["broken_code"]), include_dirs=[inc_dir], defines=["WITH_EDITORONLY_DATA=0"]
                )
                assert not v_fail.passed, f"{t['task_id']} broken_code must fail WITH_EDITORONLY_DATA=0"
    finally:
        ue_pack.close()

    print(
        "Counterfactual Scope Pairs Verified: 4/4 pairs 100% byte-identical A4 prompts, "
        "0/8 Day-1 bypass, 8/8 reference_fix pass native msvc_cl."
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()

    tasks = build_counterfactual_tasks()
    out_path = ROOT / "tasks" / "counterfactual_scope_manifest.json"
    out_path.write_text(json.dumps(tasks, indent=2), encoding="utf-8")
    print(f"Wrote {len(tasks)} counterfactual scope tasks to {out_path}")
    if args.verify:
        verify_counterfactual_pairs(tasks)


if __name__ == "__main__":
    main()
