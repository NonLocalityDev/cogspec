"""Zero-dependency stdlib unit tests verifying CogSpec v1.0 microkernel invariants."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cogspec.cgx_pack import (
    DIRECT_IO_ELIGIBLE,
    LoadoutMemoryBus,
    MountedPack,
    PAGE_ALIGN,
    ParabolicScopeKV,
    pack_cgx,
)
from cogspec.oracle_gate import verify_path_capability
from cogspec.register_file import (
    ACCESS_PRIVATE,
    GUARD_WITH_EDITORONLY_DATA,
    scan_cpp_header_to_line,
)


class CogSpecMicrokernelTests(unittest.TestCase):
    def test_16kib_page_alignment_and_zero_copy_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_pack = Path(tmp) / "ue5.cgx.pack"
            offsets = pack_cgx(ROOT / "cartridges" / "ue5-cpp-hygiene.cgx", out_pack)
            for name, off in offsets.items():
                self.assertEqual(off % PAGE_ALIGN, 0, f"Lump {name} misaligned: {off}")

            mp = MountedPack(out_pack)
            try:
                hit = mp.lookup_symbol("TObjectPtr")
                self.assertIsNotNone(hit)
                self.assertEqual(hit["entry_id"], "ue5_e01")
                alias_hit = mp.lookup_symbol("UObject*")
                self.assertIsNotNone(alias_hit)
                self.assertEqual(alias_hit["symbol"], "TObjectPtr")
            finally:
                mp.close()

    def test_pak_reverse_mount_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p1 = Path(tmp) / "base.cgx.pack"
            p2 = Path(tmp) / "override.cgx.pack"
            pack_cgx(ROOT / "cartridges" / "ue5-cpp-hygiene.cgx", p1)
            pack_cgx(ROOT / "cartridges" / "blender5-bpy-drift.cgx", p2)
            m1, m2 = MountedPack(p1), MountedPack(p2)
            try:
                bus = LoadoutMemoryBus([m1, m2])
                self.assertEqual(bus.lookup("bgl_removed")["entry_id"], "b5_e02")
                self.assertEqual(bus.lookup("core/ue5-cpp-hygiene::TObjectPtr")["entry_id"], "ue5_e01")
            finally:
                m1.close()
                m2.close()

    def test_156_byte_split_ring_isolation_and_cpp_clicker(self) -> None:
        header = """#ifndef GAMESAMPLE_PAWN_H
#define GAMESAMPLE_PAWN_H
class AGameSamplePawn {
public:
    int Health = 100;
private:
#if WITH_EDITORONLY_DATA
    int DebugIcon = 1;
#endif
    float Shield = 50.0f;
};
#endif
"""
        reg_inside_guard = scan_cpp_header_to_line(header, target_line_1based=8)
        self.assertEqual(len(reg_inside_guard.pack_156b()), 156)
        self.assertEqual(reg_inside_guard.access_mode, ACCESS_PRIVATE)
        self.assertNotEqual(reg_inside_guard.guard_bitmask & GUARD_WITH_EDITORONLY_DATA, 0)
        self.assertEqual(
            reg_inside_guard.to_trace_dict()["editoronly_data_scope"],
            "ALREADY_INSIDE_WITH_EDITORONLY_DATA",
        )

        reg_after_guard = scan_cpp_header_to_line(header, target_line_1based=10)
        self.assertEqual(reg_after_guard.access_mode, ACCESS_PRIVATE)
        self.assertEqual(reg_after_guard.guard_bitmask, 0)
        self.assertEqual(
            reg_after_guard.to_trace_dict()["editoronly_data_scope"],
            "UNGUARDED_SHIPPING_RUNTIME",
        )

        reg_after_guard.write_skill_scratch(0, 0, b"UE5_STATE")
        self.assertEqual(reg_after_guard.read_skill_scratch(1), b"\x00" * 20)
        with self.assertRaises(PermissionError):
            reg_after_guard.write_skill_scratch(0, 16, b"OVERFLOW_20B")

    def test_parabolic_hull_exact_latest_write_no_float_aliasing(self) -> None:
        kv = ParabolicScopeKV([])
        kv = kv.write(50000, 1, "old_scope")
        kv = kv.write(50001, 2, "neighbor_scope")
        kv = kv.write(50000, 9999, "latest_scope")
        self.assertEqual(kv.read_latest(50000), "latest_scope")
        self.assertEqual(kv.read_latest(50001), "neighbor_scope")

    def test_protected_sink_denylist_blocks_build_rce(self) -> None:
        self.assertFalse(verify_path_capability("Source/GameSample/GameSample.Build.cs", ["Source/**/*"]).passed)
        self.assertFalse(verify_path_capability("GameSample.uproject", ["*"]).passed)
        self.assertFalse(verify_path_capability(".agents/rules/scientific-firewall.md", ["*"]).passed)
        self.assertTrue(verify_path_capability("Source/GameSample/Weapons/Rifle.h", ["Source/**/*.h"]).passed)

    def test_direct_io_mount_and_aligned_symbol_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_pack = Path(tmp) / "ue5_dio.cgx.pack"
            pack_cgx(ROOT / "cartridges" / "ue5-cpp-hygiene.cgx", out_pack)
            mp = MountedPack(out_pack, mount_mode="direct_io")
            try:
                self.assertEqual(mp.mount_mode, "direct_io")
                self.assertEqual(mp.flags & DIRECT_IO_ELIGIBLE, DIRECT_IO_ELIGIBLE)
                self.assertTrue(mp.direct_io_eligible)
                reads_before = mp.direct_io_reads
                hit = mp.lookup_symbol("TObjectPtr")
                self.assertIsNotNone(hit)
                self.assertEqual(hit["entry_id"], "ue5_e01")
                self.assertGreaterEqual(mp.direct_io_reads, reads_before + 1)
                self.assertEqual(mp.direct_io_bytes % PAGE_ALIGN, 0)
            finally:
                mp.close()


if __name__ == "__main__":
    unittest.main()
