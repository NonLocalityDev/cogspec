"""Tests for native MSVC cl.exe oracle, Wake suite Day-1/Day-2 lifecycle, and public IP hygiene."""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from cogspec.oracle_gate import run_clang_syntax_oracle
from generate_wake_suite import build_wake_tasks, verify_wake_lifecycle


class WakeAndCompilerTests(unittest.TestCase):
    def test_native_msvc_oracle_rejects_broken_cpp_and_passes_valid(self) -> None:
        inc_dir = ROOT / "tasks" / "cpp_ue5" / "include"
        valid_cpp = (ROOT / "tasks" / "cpp_ue5" / "WeaponHeader_01.h").read_text(encoding="utf-8")
        v_ok = run_clang_syntax_oracle(valid_cpp, include_dirs=[inc_dir])
        self.assertIn(v_ok.backend, ("msvc_cl", "clang++"))
        self.assertTrue(v_ok.passed, f"Valid header failed {v_ok.backend}: {v_ok.compiler_stderr}")

        broken_cpp = "int broken_syntax_var = ;"
        v_bad = run_clang_syntax_oracle(broken_cpp, include_dirs=[inc_dir])
        self.assertIn(v_bad.backend, ("msvc_cl", "clang++"))
        self.assertFalse(v_bad.passed, "Native C++ compiler must reject invalid syntax")

    def test_msvc_oracle_dual_editor_defines(self) -> None:
        inc_dir = ROOT / "tasks" / "cpp_ue5" / "include"
        unguarded = '#include "UE5MinimalStub.h"\nclass AFoo { TObjectPtr<UBillboardComponent> Sprite = nullptr; };\n'
        v_ship_bad = run_clang_syntax_oracle(unguarded, include_dirs=[inc_dir], defines=["WITH_EDITORONLY_DATA=0"])
        self.assertFalse(v_ship_bad.passed, "Unguarded UBillboardComponent must fail WITH_EDITORONLY_DATA=0")

        guarded = (
            '#include "UE5MinimalStub.h"\nclass AFoo {\n'
            "#if WITH_EDITORONLY_DATA\n    TObjectPtr<UBillboardComponent> Sprite = nullptr;\n#endif\n};\n"
        )
        v_ship_ok = run_clang_syntax_oracle(guarded, include_dirs=[inc_dir], defines=["WITH_EDITORONLY_DATA=0"])
        v_ed_ok = run_clang_syntax_oracle(guarded, include_dirs=[inc_dir], defines=["WITH_EDITORONLY_DATA=1"])
        self.assertTrue(v_ship_ok.passed, f"Guarded code failed WITH_EDITORONLY_DATA=0: {v_ship_ok.compiler_stderr}")
        self.assertTrue(v_ed_ok.passed, f"Guarded code failed WITH_EDITORONLY_DATA=1: {v_ed_ok.compiler_stderr}")

    def test_wake_suite_unseen_day1_and_crystallized_day2(self) -> None:
        tasks = build_wake_tasks()
        self.assertEqual(len(tasks), 12)
        verify_wake_lifecycle(tasks)

    def test_repo_is_ip_clean(self) -> None:
        forbidden = (
            "Ring" + "world",
            "Halo" + "Remastered",
            "Admin_" + "RWA",
        )
        forbidden_regexes = (
            re.compile(r"[A-Za-z]:\\Users\\"),
            re.compile(r"[A-Za-z]:/Users/"),
            re.compile(r"(?i)\b[d-z]:[/\\]LocalAI\b"),
            re.compile(r"drive\.google\.com/drive/folders/"),
        )
        for p in ROOT.rglob("*"):
            if not p.is_file():
                continue
            if any(part in (".git", "build", "__pycache__", ".venv") for part in p.parts):
                continue
            text = p.read_text(encoding="utf-8", errors="ignore")
            for tok in forbidden:
                self.assertNotIn(tok, text, f"IP leak '{tok}' found in {p}")
            if p.resolve() != Path(__file__).resolve():
                for rx in forbidden_regexes:
                    self.assertIsNone(rx.search(text), f"Personal/local path leak '{rx.pattern}' found in {p}")


if __name__ == "__main__":
    unittest.main()
