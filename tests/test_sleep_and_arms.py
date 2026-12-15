"""Tests for Windows RSS, real Blender 5.1 oracle, Day-1->Day-2 Sleep Crystallization, and Multi-Arm separation."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cogspec.cgx_pack import MountedPack, pack_cgx
from cogspec.crystallizer import apply_deterministic_rules, crystallize_traces
from cogspec.loadout_runner import _apply_fenced_span_patch, _get_rss_mb, run_multiarm_benchmark
from cogspec.oracle_gate import _find_blender_bin, run_headless_blender_oracle


class SleepAndMultiArmTests(unittest.TestCase):
    def test_real_rss_nonzero(self) -> None:
        rss = _get_rss_mb()
        self.assertGreater(rss, 1.0, f"Expected positive RSS in MiB, got {rss}")

    def test_blender_oracle_rejects_broken_and_passes_fixed(self) -> None:
        broken = (ROOT / "tasks" / "blender5_bpy" / "bake_pipeline_01.py").read_text(encoding="utf-8")
        fixed = (
            "# Headless Blender 5.3 Canary Task #1\n"
            "import bpy\n"
            "import gpu\n\n"
            "def configure_headless_bake(strip):\n"
            "    bpy.context.scene.cycles.samples = 64\n"
            "    pass  # Blender 5.3 converts strip color space on demand\n"
            "    return 1\n"
        )
        verdict_fixed = run_headless_blender_oracle(fixed)
        self.assertTrue(verdict_fixed.passed, f"Fixed Blender script failed: {verdict_fixed.compiler_stderr}")

        if _find_blender_bin() is not None:
            self.assertEqual(verdict_fixed.backend, "blender")
            verdict_broken = run_headless_blender_oracle(broken)
            self.assertFalse(verdict_broken.passed, "Real Blender 5.x must reject `import bgl`")
            self.assertEqual(verdict_broken.backend, "blender")

    def test_wake_to_sleep_crystallization_day1_to_day2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cart_copy = tmp_dir / "ue5-cpp-hygiene.cgx"
            shutil.copytree(ROOT / "cartridges" / "ue5-cpp-hygiene.cgx", cart_copy)

            novel_broken = "    UObject* RawTargetRef = nullptr;"
            novel_fixed = "    TObjectPtr<UObject> RawTargetRef = nullptr;"

            # Day 1: novel line not yet in rules.jsonl
            rules_before = (cart_copy / "behavior" / "rules.jsonl").read_text(encoding="utf-8")
            day1_out, fired_day1 = apply_deterministic_rules(novel_broken, rules_before)
            self.assertEqual(fired_day1, [])
            self.assertEqual(day1_out, novel_broken)

            # Sleep: crystallize verified Wake trace into rules.jsonl and pack .cgx.pack
            traces_path = tmp_dir / "wake_traces.jsonl"
            traces_path.write_text(
                json.dumps(
                    {
                        "code_before": novel_broken,
                        "code_after": novel_fixed,
                        "oracle_passed": True,
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            added = crystallize_traces(traces_path, cart_copy)
            self.assertEqual(added, 1)

            pack_path = tmp_dir / "ue5_day2.cgx.pack"
            pack_cgx(cart_copy, pack_path)
            mp = MountedPack(pack_path)
            try:
                day2_rules = mp.read_lump("RULES_WIT").decode("utf-8")
                day2_out, fired_day2 = apply_deterministic_rules(novel_broken, day2_rules)
                self.assertEqual(day2_out, novel_fixed)
                self.assertEqual(len(fired_day2), 1)
                self.assertTrue(fired_day2[0].startswith("cryst_"))

                # Generalized $ID_0 anti-unification: renamed identifier also fixed at 0 tokens, float* untouched
                twin_broken = "    UObject* AmbientTargetRef = nullptr;\n    float* RawBuf = nullptr;"
                twin_out, twin_fired = apply_deterministic_rules(twin_broken, day2_rules)
                self.assertEqual(
                    twin_out,
                    "    TObjectPtr<UObject> AmbientTargetRef = nullptr;\n    float* RawBuf = nullptr;",
                )
                self.assertEqual(twin_fired, fired_day2)
            finally:
                mp.close()

    def test_fenced_span_patch_and_no_op_safety(self) -> None:
        src = "class A {\n    UPROPERTY()\n    UAudioComponent* FoleyAudio = nullptr;\n};\n"
        reply = (
            "<think>checking...</think>\n"
            "<<<BAD\n"
            "UAudioComponent* FoleyAudio = nullptr;\n"
            ">>>GOOD\n"
            "TObjectPtr<UAudioComponent> FoleyAudio = nullptr;\n"
            "<<<END\n"
        )
        patched, pair, err = _apply_fenced_span_patch(src, reply)
        self.assertIsNone(err)
        self.assertIsNotNone(pair)
        self.assertIn("    TObjectPtr<UAudioComponent> FoleyAudio = nullptr;\n", patched)

        # Unmatched / malformed reply must return unchanged src + patch_apply_no_op
        bad_patched, bad_pair, bad_err = _apply_fenced_span_patch(src, "Here is some broken text")
        self.assertEqual(bad_patched, src)
        self.assertIsNone(bad_pair)
        self.assertEqual(bad_err, "patch_apply_no_op")

    def test_multiarm_dry_run_separates_a1_a4_and_a5(self) -> None:
        manifest = json.loads((ROOT / "tasks" / "canary_manifest.json").read_text(encoding="utf-8"))
        sample = [
            next(t for t in manifest if t["track"] == "cpp_ue5"),
            next(t for t in manifest if t["track"] == "blender5_bpy"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ue_pack_path = tmp_dir / "ue5-cpp-hygiene.cgx.pack"
            b5_pack_path = tmp_dir / "blender5-bpy-drift.cgx.pack"
            pack_cgx(ROOT / "cartridges" / "ue5-cpp-hygiene.cgx", ue_pack_path)
            pack_cgx(ROOT / "cartridges" / "blender5-bpy-drift.cgx", b5_pack_path)
            ue_pack = MountedPack(ue_pack_path)
            b5_pack = MountedPack(b5_pack_path)
            try:
                profiles = run_multiarm_benchmark(
                    tasks=sample,
                    arms=["A1", "A4", "A5"],
                    ue_pack=ue_pack,
                    b5_pack=b5_pack,
                    include_dir=ROOT / "tasks" / "cpp_ue5" / "include",
                    endpoint=None,
                )
            finally:
                ue_pack.close()
                b5_pack.close()

        a1 = [p for p in profiles if p["arm"] == "A1_monolith_token_maxx"]
        a4 = [p for p in profiles if p["arm"] == "A4_ablated_no_registers"]
        a5 = [p for p in profiles if p["arm"] == "A5_cog_engine"]
        self.assertEqual(sum(1 for p in a1 if p["passed"]), 0)
        self.assertEqual(sum(1 for p in a4 if p["passed"]), 0)
        self.assertEqual(sum(1 for p in a5 if p["passed"]), 2)
        self.assertTrue(all(p["engine_tokens_used"] == 0 for p in a5))
        self.assertTrue(all(p["vram_resident_mb"] == 0.0 for p in a5))


if __name__ == "__main__":
    unittest.main()
