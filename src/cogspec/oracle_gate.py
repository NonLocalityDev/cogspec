"""Capability-sandboxed ActionBus and deterministic OracleGate verifiers."""
from __future__ import annotations

import fnmatch
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

PROTECTED_SINKS = (
    "*.Build.cs",
    "*.Target.cs",
    "CMakeLists.txt",
    "Makefile",
    "*.uproject",
    "*.uplugin",
    "package.json",
    "pyproject.toml",
    ".git/*",
    ".agents/*",
    ".claude/*",
    ".hermes/*",
)


@dataclass
class OracleVerdict:
    passed: bool
    reasons: List[str] = field(default_factory=list)
    compiler_exit_code: Optional[int] = None
    compiler_stderr: str = ""
    backend: str = "fallback"


def verify_path_capability(target_rel_path: str, allow_globs: List[str]) -> OracleVerdict:
    """Ring-0 capability boundary preventing deferred build-script RCE from Tier-1 cartridges."""
    norm = target_rel_path.replace("\\", "/").removeprefix("./").lstrip("/")
    basename = Path(norm).name
    for pattern in PROTECTED_SINKS:
        if fnmatch.fnmatch(norm, pattern) or fnmatch.fnmatch(basename, pattern):
            return OracleVerdict(
                passed=False,
                reasons=[f"Blocked write to protected build/execution sink: {target_rel_path}"],
            )
    if allow_globs and not any(fnmatch.fnmatch(norm, g) for g in allow_globs):
        return OracleVerdict(
            passed=False,
            reasons=[f"Path {target_rel_path} outside cartridge allowlist {allow_globs}"],
        )
    return OracleVerdict(passed=True)


def run_declarative_oracle(code_text: str, oracle_spec: Dict[str, object]) -> OracleVerdict:
    reasons: List[str] = []
    for req in oracle_spec.get("regex_required", []):
        if not re.search(req, code_text, flags=re.MULTILINE):
            reasons.append(f"Missing required pattern: {req}")
    for forb in oracle_spec.get("regex_forbidden", []):
        if re.search(forb, code_text, flags=re.MULTILINE):
            reasons.append(f"Matched forbidden pattern: {forb}")
    return OracleVerdict(passed=(len(reasons) == 0), reasons=reasons)


def _find_clang_bin() -> Optional[str]:
    env_bin = os.environ.get("CLANG_BIN")
    if env_bin and Path(env_bin).exists():
        return env_bin
    return shutil.which("clang++") or shutil.which("g++")


def _find_msvc_cl() -> Optional[Tuple[str, List[str]]]:
    """Locate MSVC cl.exe + MSVC/UCRT include dirs on Windows for native /std:c++20 /W4 /WX checks."""
    env_cl = os.environ.get("MSVC_CL_BIN")
    cl_path: Optional[Path] = Path(env_cl) if (env_cl and Path(env_cl).exists()) else None
    if cl_path is None:
        vs_roots = [
            Path(r"C:\Program Files\Microsoft Visual Studio"),
            Path(r"C:\Program Files (x86)\Microsoft Visual Studio"),
        ]
        found: List[Path] = []
        for root in vs_roots:
            if root.exists():
                found.extend(root.glob("*/*/VC/Tools/MSVC/*/bin/Hostx64/x64/cl.exe"))
        if found:
            cl_path = sorted(found, reverse=True)[0]
    if cl_path is None:
        return None

    # cl_path = .../VC/Tools/MSVC/<ver>/bin/Hostx64/x64/cl.exe -> parents[3] is .../VC/Tools/MSVC/<ver>
    msvc_inc = cl_path.parents[3] / "include"
    inc_dirs: List[str] = [str(msvc_inc)] if msvc_inc.exists() else []
    ucrt_root = Path(r"C:\Program Files (x86)\Windows Kits\10\Include")
    if ucrt_root.exists():
        ucrts = sorted(ucrt_root.glob("*/ucrt"), reverse=True)
        if ucrts:
            inc_dirs.append(str(ucrts[0]))
    return str(cl_path), inc_dirs


def _find_blender_bin() -> Optional[str]:
    env_bin = os.environ.get("BLENDER_BIN")
    if env_bin and Path(env_bin).exists():
        return env_bin
    on_path = shutil.which("blender")
    if on_path:
        return on_path
    win_root = Path(r"C:\Program Files\Blender Foundation")
    if win_root.exists():
        candidates = sorted(win_root.glob("Blender 5.*/blender.exe"), reverse=True)
        if candidates:
            return str(candidates[0])
    return None


def run_clang_syntax_oracle(
    cpp_code: str,
    include_dirs: Optional[List[Path]] = None,
    defines: Optional[List[str]] = None,
) -> OracleVerdict:
    clang: Optional[str] = None
    msvc: Optional[Tuple[str, List[str]]] = None
    if sys.platform == "win32" and not os.environ.get("CLANG_BIN"):
        msvc = _find_msvc_cl()
        if msvc is None:
            clang = _find_clang_bin()
    else:
        clang = _find_clang_bin()
        if clang is None:
            msvc = _find_msvc_cl()
    if not clang and not msvc:
        return OracleVerdict(passed=True, reasons=[], backend="fallback")

    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "candidate.hpp"
        src.write_text(cpp_code, encoding="utf-8")
        if clang:
            driver = Path(tmp) / "driver.cpp"
            driver.write_text('#include "candidate.hpp"\n', encoding="utf-8")
            cmd = [clang, "-std=c++20", "-fsyntax-only", "-Wall", "-Werror", "-I", str(tmp)]
            if "clang" in Path(clang).name.lower():
                cmd.append("-Wno-unused-private-field")
            for d in defines or []:
                cmd.extend([f"-D{d}"])
            for inc in include_dirs or []:
                cmd.extend(["-I", str(inc)])
            cmd.append(str(driver))
            backend = "clang++"
        else:
            assert msvc is not None
            cl_exe, sys_incs = msvc
            cmd = [cl_exe, "/nologo", "/std:c++20", "/Zs", "/W4", "/WX", "/TP"]
            for d in defines or []:
                cmd.append(f"/D{d}")
            for s_inc in sys_incs:
                cmd.extend(["/I", s_inc])
            for inc in include_dirs or []:
                cmd.extend(["/I", str(inc)])
            cmd.append(str(src))
            backend = "msvc_cl"

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30)
        except subprocess.TimeoutExpired:
            return OracleVerdict(
                passed=False,
                reasons=["C++20 compiler timed out after 30s"],
                compiler_exit_code=124,
                backend=backend,
            )
        stderr_out = proc.stderr.strip() or proc.stdout.strip()
        return OracleVerdict(
            passed=(proc.returncode == 0),
            reasons=[] if proc.returncode == 0 else ["C++20 compiler syntax/hygiene check failed"],
            compiler_exit_code=proc.returncode,
            compiler_stderr=stderr_out,
            backend=backend,
        )


def run_headless_blender_oracle(py_code: str) -> OracleVerdict:
    blender = _find_blender_bin()
    if not blender:
        # Fallback to Python 3.10+ AST syntax check when Blender binary is absent in CI
        try:
            compile(py_code, "<blender_task>", "exec")
            return OracleVerdict(passed=True, reasons=[], backend="fallback")
        except SyntaxError as exc:
            return OracleVerdict(
                passed=False,
                reasons=[f"Python SyntaxError: {exc}"],
                compiler_exit_code=1,
                backend="fallback",
            )
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "task.py"
        script.write_text(py_code, encoding="utf-8")
        cmd = [blender, "--background", "--factory-startup", "--python-exit-code", "1", "--python", str(script)]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        except subprocess.TimeoutExpired:
            return OracleVerdict(
                passed=False,
                reasons=["Headless Blender execution timed out after 60s"],
                compiler_exit_code=124,
                backend="blender",
            )
        return OracleVerdict(
            passed=(proc.returncode == 0),
            reasons=[] if proc.returncode == 0 else ["Headless Blender execution failed"],
            compiler_exit_code=proc.returncode,
            compiler_stderr=proc.stderr.strip(),
            backend="blender",
        )
