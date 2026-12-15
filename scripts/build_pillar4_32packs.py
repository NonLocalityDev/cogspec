"""Builds 32 IP-clean .cgx.pack cartridges + 20-task General C++20/Python 3.12 Retention Suite."""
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
from cogspec.loadout_runner import _get_rss_mb, _run_track_oracle

DOMAINS = [
    ("vulkan_14", "Vulkan 1.4 Graphics"),
    ("dx12_render", "DirectX 12 Render Graph"),
    ("metal4_gpu", "Metal 4 Command Buffers"),
    ("sdl3_window", "SDL3 Window & Input"),
    ("dear_imgui", "Dear ImGui Immediate UI"),
    ("physx5_sim", "PhysX 5 Rigid Body"),
    ("jolt_physics", "Jolt Physics Solver"),
    ("box2d_v3", "Box2D v3 2D Solver"),
    ("bullet3_col", "Bullet3 Collision"),
    ("recast_nav", "Recast/Detour NavMesh"),
    ("entt_ecs", "EnTT Registry ECS"),
    ("flecs_ecs", "Flecs Archetype ECS"),
    ("fmod_audio", "FMOD Studio DSP"),
    ("wwise_audio", "Wwise Spatial Audio"),
    ("steam_net", "SteamNetworkingSockets"),
    ("enet_udp", "ENet Reliable UDP"),
    ("flatbuffers", "FlatBuffers Zero-Copy"),
    ("capnproto", "Cap'n Proto RPC"),
    ("sqlite3_wal", "SQLite3 WAL Engine"),
    ("spirv_opt", "SPIR-V Shader IR"),
    ("wgsl_compute", "WGSL Compute Pipelines"),
    ("glsl_460", "GLSL 460 Core"),
    ("openxr_vr", "OpenXR 1.1 Runtime"),
    ("godot4_gdext", "Godot 4 GDExtension"),
    ("unity_burst", "Unity Burst SIMD"),
    ("luajit_ffi", "LuaJIT FFI Bindings"),
    ("py312_typing", "Python 3.12 Typing"),
    ("cmake_330", "CMake 3.30 Presets"),
    ("clang_tidy", "Clang-Tidy C++20 Checks"),
    ("tracy_prof", "Tracy Frame Profiler"),
]


def build_32_packs(out_dir: Path) -> List[Dict[str, str]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    records: List[Dict[str, str]] = []

    p1 = out_dir / "pack_01_ue5-cpp-hygiene.cgx.pack"
    pack_cgx(ROOT / "cartridges" / "ue5-cpp-hygiene.cgx", p1)
    records.append({"pack_id": "ue5-cpp-hygiene", "path": str(p1), "probe_symbol": "TObjectPtr"})

    p2 = out_dir / "pack_02_blender5-bpy-drift.cgx.pack"
    pack_cgx(ROOT / "cartridges" / "blender5-bpy-drift.cgx", p2)
    records.append({"pack_id": "blender5-bpy-drift", "path": str(p2), "probe_symbol": "bgl_removed"})

    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)
        for idx, (slug, title) in enumerate(DOMAINS, start=3):
            cgx_dir = tmp_root / f"{slug}.cgx"
            (cgx_dir / "knowledge").mkdir(parents=True, exist_ok=True)
            (cgx_dir / "behavior").mkdir(parents=True, exist_ok=True)
            (cgx_dir / "verify").mkdir(parents=True, exist_ok=True)

            manifest = {
                "id": f"core/{slug}",
                "kind": "knowledge",
                "version": "1.0.0",
                "title": title,
                "capabilities": {"allowed_paths": ["src/**/*"]},
            }
            (cgx_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            entries: List[str] = []
            probe_sym = f"{slug}_api_01"
            for k in range(1, 17):
                sym = f"{slug}_api_{k:02d}"
                rec = {
                    "entry_id": f"{slug}_e{k:02d}",
                    "symbol": sym,
                    "aliases": [f"{slug}_v{k:02d}"],
                    "category": slug,
                    "typed_value": (
                        f"[{title}] Contract #{k:02d}: validate resource handles, explicit lifetime ownership, "
                        f"thread-safe command submission, and deterministic error codes for {sym} across frame boundaries."
                    ),
                    "pvs_tags": [slug, "systems", "api_contract"],
                }
                entries.append(json.dumps(rec))
            (cgx_dir / "knowledge" / "entries.jsonl").write_text("\n".join(entries) + "\n", encoding="utf-8")
            (cgx_dir / "behavior" / "rules.jsonl").write_text("", encoding="utf-8")
            (cgx_dir / "verify" / "oracle.json").write_text("{}", encoding="utf-8")

            out_pack = out_dir / f"pack_{idx:02d}_{slug}.cgx.pack"
            pack_cgx(cgx_dir, out_pack)
            records.append({"pack_id": f"core/{slug}", "path": str(out_pack), "probe_symbol": probe_sym})

    (out_dir / "manifest_32packs.json").write_text(json.dumps(records, indent=2), encoding="utf-8")
    return records


def build_retention_20_tasks() -> List[Dict[str, object]]:
    cpp_specs = [
        (
            "ret_cpp_01",
            "#pragma once\ninline int compute_step(double dt) {\n    int ticks{dt};\n    return ticks;\n}\n",
            "int ticks{dt};",
            "int ticks = static_cast<int>(dt);",
            {"regex_required": [r"static_cast<int>\(dt\)"], "regex_forbidden": [r"int ticks\{dt\};"]},
        ),
        (
            "ret_cpp_02",
            "#pragma once\nstruct Counter {\n    int val = 5;\n    int get() { return val; }\n};\ninline int read_counter(const Counter& c) { return c.get(); }\n",
            "int get() { return val; }",
            "int get() const { return val; }",
            {"regex_required": [r"int get\(\) const"], "regex_forbidden": []},
        ),
        (
            "ret_cpp_03",
            "#pragma once\n#include <memory>\ninline std::unique_ptr<int> transfer(std::unique_ptr<int> p) {\n    std::unique_ptr<int> q = p;\n    return q;\n}\n",
            "std::unique_ptr<int> q = p;",
            "std::unique_ptr<int> q = std::move(p);",
            {"regex_required": [r"std::move\(p\)"], "regex_forbidden": [r"q = p;"]},
        ),
        (
            "ret_cpp_04",
            "#pragma once\ninline int clamp_val(int x, int lo, int hi) {\n    return std::clamp(x, lo, hi);\n}\n",
            "#pragma once",
            "#pragma once\n#include <algorithm>",
            {"regex_required": [r"#include\s*<algorithm>"], "regex_forbidden": []},
        ),
        (
            "ret_cpp_05",
            "#pragma once\nstruct BaseOp {\n    virtual int run(int x) const { return x; }\n    virtual ~BaseOp() = default;\n};\nstruct DerivedOp : BaseOp {\n    int run(int x) override { return x + 1; }\n};\n",
            "int run(int x) override { return x + 1; }",
            "int run(int x) const override { return x + 1; }",
            {"regex_required": [r"int run\(int x\) const override"], "regex_forbidden": []},
        ),
        (
            "ret_cpp_06",
            "#pragma once\nenum class Mode { Idle, Active };\ninline bool is_active(Mode m) {\n    return m == Active;\n}\n",
            "return m == Active;",
            "return m == Mode::Active;",
            {"regex_required": [r"Mode::Active"], "regex_forbidden": [r"m == Active;"]},
        ),
        (
            "ret_cpp_07",
            "#pragma once\ninline int sum_flag(bool ok) {\n    int acc;\n    if (ok) { acc = 10; }\n    return acc;\n}\n",
            "int acc;",
            "int acc = 0;",
            {"regex_required": [r"int acc = 0;"], "regex_forbidden": [r"^\s*int acc;\s*$"]},
        ),
        (
            "ret_cpp_08",
            "#pragma once\ninline int safe_div(int a, int b) {\n    if (b == 0) { return 0; }\n    int r = a / b;\n}\n",
            "int r = a / b;",
            "return a / b;",
            {"regex_required": [r"return a / b;"], "regex_forbidden": []},
        ),
        (
            "ret_cpp_09",
            "#pragma once\n#include <string_view>\ninline std::size_t name_len(std::string_view sv) {\n    return sv.len();\n}\n",
            "return sv.len();",
            "return sv.size();",
            {"regex_required": [r"sv\.size\(\)"], "regex_forbidden": [r"sv\.len\(\)"]},
        ),
        (
            "ret_cpp_10",
            "#pragma once\nconstexpr int square_val(int x) {\n    static int calls = 0;\n    ++calls;\n    return x * x;\n}\n",
            "    static int calls = 0;\n    ++calls;\n    return x * x;",
            "    return x * x;",
            {"regex_required": [r"return x \* x;"], "regex_forbidden": [r"static int calls"]},
        ),
    ]

    py_specs = [
        (
            "ret_py_01",
            "def append_item(val, bucket=[]):\n    bucket.append(val)\n    return bucket\n\na = append_item(1)\nb = append_item(2)\nassert a == [1] and b == [2]\n",
            "def append_item(val, bucket=[]):\n    bucket.append(val)\n    return bucket",
            "def append_item(val, bucket=None):\n    if bucket is None:\n        bucket = []\n    bucket.append(val)\n    return bucket",
            {"regex_required": [r"bucket=None"], "regex_forbidden": [r"bucket=\[\]"]},
        ),
        (
            "ret_py_02",
            "def midpoint(lo: int, hi: int) -> int:\n    return (lo + hi) / 2\n\nassert midpoint(1, 4) == 2 and isinstance(midpoint(1, 4), int)\n",
            "return (lo + hi) / 2",
            "return (lo + hi) // 2",
            {"regex_required": [r"// 2"], "regex_forbidden": []},
        ),
        (
            "ret_py_03",
            "def read_port(cfg: dict) -> int:\n    return cfg['port']\n\nassert read_port({}) == 8080\n",
            "return cfg['port']",
            "return int(cfg.get('port', 8080))",
            {"regex_required": [r"\.get\("], "regex_forbidden": []},
        ),
        (
            "ret_py_04",
            "def last_two(items: list[int]) -> list[int]:\n    return items[-2:-1]\n\nassert last_two([10, 20, 30]) == [20, 30]\n",
            "return items[-2:-1]",
            "return items[-2:]",
            {"regex_required": [r"items\[-2:\]"], "regex_forbidden": [r"items\[-2:-1\]"]},
        ),
        (
            "ret_py_05",
            "def sort_by_score(rows: list[tuple[str, int]]) -> list[str]:\n    ordered = sorted(rows, key=lambda r: r[0], reverse=True)\n    return [r[0] for r in ordered]\n\nassert sort_by_score([('z', 10), ('a', 99)]) == ['a', 'z']\n",
            "ordered = sorted(rows, key=lambda r: r[0], reverse=True)",
            "ordered = sorted(rows, key=lambda r: r[1], reverse=True)",
            {"regex_required": [r"r\[1\]"], "regex_forbidden": []},
        ),
        (
            "ret_py_06",
            "def all_positive(nums: list[int]) -> bool:\n    return any(n > 0 for n in nums)\n\nassert all_positive([1, -2, 3]) is False\n",
            "return any(n > 0 for n in nums)",
            "return all(n > 0 for n in nums)",
            {"regex_required": [r"return all\("], "regex_forbidden": [r"return any\("]},
        ),
        (
            "ret_py_07",
            "def clone_and_push(src: list[int], val: int) -> list[int]:\n    out = src\n    out.append(val)\n    return out\n\norig = [1, 2]\nres = clone_and_push(orig, 3)\nassert orig == [1, 2] and res == [1, 2, 3]\n",
            "out = src",
            "out = list(src)",
            {"regex_required": [r"list\(src\)"], "regex_forbidden": []},
        ),
        (
            "ret_py_08",
            "import re\ndef extract_num(text: str) -> str:\n    m = re.search(r'id=(\\d+)', text)\n    return m.group(0) if m else ''\n\nassert extract_num('id=42') == '42'\n",
            "return m.group(0) if m else ''",
            "return m.group(1) if m else ''",
            {"regex_required": [r"m\.group\(1\)"], "regex_forbidden": [r"m\.group\(0\)"]},
        ),
        (
            "ret_py_09",
            "def product(vals: list[int]) -> int:\n    acc = 0\n    for v in vals:\n        acc *= v\n    return acc\n\nassert product([2, 3, 4]) == 24\n",
            "acc = 0",
            "acc = 1",
            {"regex_required": [r"acc = 1"], "regex_forbidden": [r"acc = 0"]},
        ),
        (
            "ret_py_10",
            "def in_closed_range(x: int, lo: int, hi: int) -> bool:\n    return lo < x < hi\n\nassert in_closed_range(5, 1, 5) is True\n",
            "return lo < x < hi",
            "return lo <= x <= hi",
            {"regex_required": [r"lo <= x <= hi"], "regex_forbidden": [r"lo < x < hi"]},
        ),
    ]

    tasks: List[Dict[str, object]] = []
    for idx, (tid, broken, bad, good, oracle) in enumerate(cpp_specs, start=1):
        lines = broken.splitlines()
        bad_first = bad.splitlines()[0].strip()
        focus_line = next((i + 1 for i, ln in enumerate(lines) if bad_first in ln), 1)
        tasks.append(
            {
                "task_id": tid,
                "track": "cpp_std",
                "target_path": f"src/std/ret_cpp_{idx:02d}.hpp",
                "focus_line": focus_line,
                "query_symbols": [],
                "monolith_baseline_tokens": 1600,
                "broken_code": broken,
                "reference_fix": broken.replace(bad, good, 1),
                "bad_span": bad,
                "good_span": good,
                "task_oracle": oracle,
            }
        )

    for idx, (tid, broken, bad, good, oracle) in enumerate(py_specs, start=1):
        lines = broken.splitlines()
        bad_first = bad.splitlines()[0].strip()
        focus_line = next((i + 1 for i, ln in enumerate(lines) if bad_first in ln), 1)
        tasks.append(
            {
                "task_id": tid,
                "track": "python_std",
                "target_path": f"src/std/ret_py_{idx:02d}.py",
                "focus_line": focus_line,
                "query_symbols": [],
                "monolith_baseline_tokens": 1400,
                "broken_code": broken,
                "reference_fix": broken.replace(bad, good, 1),
                "bad_span": bad,
                "good_span": good,
                "task_oracle": oracle,
            }
        )
    return tasks


def verify_pillar4(records: List[Dict[str, str]], tasks: List[Dict[str, object]]) -> None:
    inc_dir = ROOT / "tasks" / "cpp_ue5" / "include"
    assert len(records) == 32, f"Expected 32 packs, got {len(records)}"
    assert len(tasks) == 20, f"Expected 20 retention tasks, got {len(tasks)}"

    for t in tasks:
        decl_b, bin_b = _run_track_oracle(t, str(t["broken_code"]), t["task_oracle"], inc_dir)  # type: ignore[arg-type]
        assert not (decl_b.passed and bin_b.passed), f"{t['task_id']} broken_code unexpectedly passed!"
        decl_g, bin_g = _run_track_oracle(t, str(t["reference_fix"]), t["task_oracle"], inc_dir)  # type: ignore[arg-type]
        assert decl_g.passed, f"{t['task_id']} ref_fix failed decl: {decl_g.reasons}"
        assert bin_g.passed, f"{t['task_id']} ref_fix failed {bin_g.backend}: {bin_g.compiler_stderr}"

    print("Retention Suite Verified: 0/20 broken pass -> 20/20 reference_fix pass (msvc_cl + python3).")
    print("\nN  | Mode      | Mount ms | RSS MB | DIO Reads | DIO Bytes | Probe Hit")
    print("-" * 76)
    for n in (1, 4, 8, 16, 32):
        for mode in ("mmap", "direct_io"):
            t0 = time.perf_counter()
            mounted = [MountedPack(Path(r["path"]), mount_mode=mode) for r in records[:n]]
            try:
                bus = LoadoutMemoryBus(mounted)
                probe_sym = records[n - 1]["probe_symbol"]
                hit = bus.lookup(probe_sym)
                assert hit is not None and hit["symbol"] == probe_sym
                elapsed = (time.perf_counter() - t0) * 1000.0
                dio_reads = sum(p.direct_io_reads for p in mounted)
                dio_bytes = sum(p.direct_io_bytes for p in mounted)
                print(
                    f"{n:<2} | {mode:<9} | {elapsed:>8.2f} | {_get_rss_mb():>6.2f} | "
                    f"{dio_reads:>9} | {dio_bytes:>9} | {probe_sym}"
                )
            finally:
                for p in mounted:
                    p.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()

    records = build_32_packs(ROOT / "build" / "pillar4_packs")
    tasks = build_retention_20_tasks()
    ret_path = ROOT / "tasks" / "pillar4_retention_20_manifest.json"
    ret_path.write_text(json.dumps(tasks, indent=2), encoding="utf-8")
    print(f"Built {len(records)} packs and {len(tasks)} retention tasks -> {ret_path}")
    if args.verify:
        verify_pillar4(records, tasks)


if __name__ == "__main__":
    main()
