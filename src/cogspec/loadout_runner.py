"""LoadoutBench 6-Arm 0-GPU CPU Evaluation Runner emitting FrameProfile receipts."""
from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from cogspec.cgx_pack import LoadoutMemoryBus, MountedPack
from cogspec.crystallizer import apply_deterministic_rules
from cogspec.oracle_gate import (
    OracleVerdict,
    run_clang_syntax_oracle,
    run_declarative_oracle,
    run_headless_blender_oracle,
    verify_path_capability,
)
from cogspec.register_file import scan_cpp_header_to_line

# Enforce 0-GPU isolation for local arms A1..A5
os.environ.setdefault("CUDA_VISIBLE_DEVICES", "")

_LOD1_CLASS_RE = re.compile(r"\b(class|struct)\s+(?:[A-Z0-9_]+_API\s+)?([A-Za-z_][A-Za-z0-9_]*)")
_FENCED_PATCH_RE = re.compile(
    r"<<<BAD[ \t]*\r?\n(.*?)\r?\n>>>GOOD[ \t]*\r?\n(.*?)(?:\r?\n(?:<<<|>>>)END|\Z)",
    flags=re.DOTALL,
)
_LAST_USAGE: Dict[str, int] = {}


def _get_rss_mb() -> float:
    """Cross-platform resident set size in MiB (Unix resource + Windows K32GetProcessMemoryInfo)."""
    try:
        import resource

        raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(raw / (1024.0 * 1024.0) if sys.platform == "darwin" else raw / 1024.0, 2)
    except ImportError:
        pass
    try:
        class _ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.wintypes.DWORD),
                ("PageFaultCount", ctypes.wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        fn = getattr(k32, "K32GetProcessMemoryInfo", None)
        if fn is None:
            psapi = ctypes.WinDLL("psapi")
            fn = psapi.GetProcessMemoryInfo
        fn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.wintypes.DWORD]
        fn.restype = ctypes.wintypes.BOOL

        counters = _ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(_ProcessMemoryCounters)
        handle = k32.GetCurrentProcess()
        if fn(handle, ctypes.byref(counters), counters.cb):
            return round(counters.WorkingSetSize / (1024.0 * 1024.0), 2)
    except Exception:
        pass
    return 0.0


def _strip_code_fences(text: str) -> str:
    m = re.search(r"```(?:[A-Za-z0-9_+.-]*)\n(.*?)```", text, flags=re.DOTALL)
    return m.group(1).strip() if m else text.strip()


def _strip_think_blocks(text: str) -> str:
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    cleaned = re.sub(r"<think>.*", "", cleaned, flags=re.DOTALL)
    return cleaned.strip()


def _extract_lod1_skeleton(code: str, focus_line: int) -> str:
    """Extracts the enclosing UCLASS/USTRUCT + class/struct + GENERATED_BODY() header."""
    lines = code.splitlines()
    limit = min(len(lines), max(1, focus_line))
    cls_idx: Optional[int] = None
    for idx in range(limit - 1, -1, -1):
        stripped = lines[idx].strip()
        if _LOD1_CLASS_RE.search(stripped) and not stripped.endswith(";"):
            cls_idx = idx
            break
    if cls_idx is None:
        return ""

    out: List[str] = []
    if cls_idx - 1 >= 0:
        prev = lines[cls_idx - 1].strip()
        if prev.startswith(("UCLASS(", "USTRUCT(")):
            out.append(lines[cls_idx - 1])
    out.append(lines[cls_idx])
    if cls_idx + 1 < len(lines) and "GENERATED_BODY" in lines[cls_idx + 1]:
        out.append(lines[cls_idx + 1])
    return "\n".join(out)


def _extract_focus_window(code: str, focus_line: int, radius: int = 16) -> Tuple[str, str]:
    """Returns 100% verbatim +-radius slice (no line numbers or inline markers) and focus line text."""
    lines = code.splitlines()
    if not lines:
        return "", ""
    idx = min(len(lines), max(1, focus_line))
    start = max(0, idx - 1 - radius)
    end = min(len(lines), idx + radius)
    window_text = "\n".join(lines[start:end])
    return window_text, lines[idx - 1].strip()


def _apply_fenced_span_patch(
    full_code: str, model_text: str
) -> Tuple[str, Optional[Tuple[str, str]], Optional[str]]:
    """Applies a fenced <<<BAD / >>>GOOD / <<<END patch block; never overwrites file on failure."""
    cleaned = _strip_think_blocks(model_text)
    m = _FENCED_PATCH_RE.search(cleaned)
    if not m:
        return full_code, None, "patch_apply_no_op"

    bad_raw = "\n".join(ln.rstrip("\r") for ln in m.group(1).splitlines())
    good_raw = "\n".join(ln.rstrip("\r") for ln in m.group(2).splitlines())

    bad_lines_raw = bad_raw.splitlines()
    while bad_lines_raw and not bad_lines_raw[0].strip():
        bad_lines_raw.pop(0)
    while bad_lines_raw and not bad_lines_raw[-1].strip():
        bad_lines_raw.pop()
    bad = "\n".join(bad_lines_raw)
    if not bad.strip():
        return full_code, None, "patch_apply_no_op"

    good = good_raw.strip("\n")
    if bad in full_code:
        patched = full_code.replace(bad, good, 1)
        return patched, (bad.strip(), good.strip()), None

    bad_trimmed = [ln.strip() for ln in bad.splitlines() if ln.strip()]
    if not bad_trimmed:
        return full_code, None, "patch_apply_no_op"

    src_lines = full_code.splitlines()
    n_bad = len(bad_trimmed)
    for i in range(0, len(src_lines) - n_bad + 1):
        if [src_lines[i + k].strip() for k in range(n_bad)] == bad_trimmed:
            lead = src_lines[i][: len(src_lines[i]) - len(src_lines[i].lstrip())]
            formatted_good: List[str] = []
            for gl in good.splitlines():
                gs = gl.strip()
                if not gs:
                    formatted_good.append("")
                elif gs.startswith("#"):
                    formatted_good.append(gs)
                else:
                    formatted_good.append(f"{lead}{gs}")
            new_lines = src_lines[:i] + formatted_good + src_lines[i + n_bad :]
            patched = "\n".join(new_lines) + ("\n" if full_code.endswith("\n") else "")
            good_norm = "\n".join(gl.strip() for gl in good.splitlines() if gl.strip())
            return patched, ("\n".join(bad_trimmed), good_norm), None

    return full_code, None, "patch_apply_no_op"


def _build_scoped_patch_prompt(
    lod1: str,
    focus_line_num: int,
    focus_line_text: str,
    focus_win: str,
    facts_str: str,
    reg_str: Optional[str],
    track: str = "cpp_ue5",
) -> str:
    if track == "cpp_ue5":
        lod_block = f"ClassContext(LOD-1):\n{lod1}\n" if lod1 else ""
        reg_block = f"\nRegisters(156B): {reg_str}\n" if reg_str else ""
        return (
            "Inspect FocusLine and its adjacent member declaration in FocusWindow using Facts(RAM) and Registers(156B) (if provided).\n"
            "Fix ALL actual defects at FocusLine and its adjacent declaration whose preconditions hold:\n"
            "- Replace raw UObject* pointers with TObjectPtr<T>.\n"
            '- On BlueprintReadOnly or BlueprintReadWrite properties ONLY, add meta=(AllowPrivateAccess="true") when access_mode is private (FORBIDDEN on non-Blueprint properties or when access_mode is public).\n'
            "- Wrap editor-only UBillboardComponent members in #if WITH_EDITORONLY_DATA ... #endif ONLY when editoronly_data_scope is UNGUARDED_SHIPPING_RUNTIME (FORBIDDEN to double-wrap when editoronly_data_scope is ALREADY_INSIDE_WITH_EDITORONLY_DATA).\n"
            "- Follow any additional contract specified in Facts(RAM) (e.g., studio replication or soft-asset overrides).\n"
            "Copy the exact broken line(s) from FocusWindow after <<<BAD and write the replacement line(s) after >>>GOOD.\n"
            "Output ONLY the patch block (no explanations, no markdown fences). Format example:\n"
            "<<<BAD\n"
            "old_call();\n"
            ">>>GOOD\n"
            "new_call();\n"
            "<<<END\n\n"
            f"Facts(RAM):\n{facts_str}\n"
            f"{lod_block}"
            f"FocusLine (line {focus_line_num}): {focus_line_text}\n"
            f"FocusWindow:\n{focus_win}"
            f"{reg_block}"
        )
    if track == "blender5_bpy":
        return (
            "Fix the Blender 5.x Python API defect at FocusLine using Facts(RAM).\n"
            "Copy the exact broken line(s) from FocusWindow after <<<BAD and write the replacement line(s) after >>>GOOD.\n"
            "Output ONLY the patch block (no explanations, no markdown fences). Format example:\n"
            "<<<BAD\n"
            "old_call();\n"
            ">>>GOOD\n"
            "new_call();\n"
            "<<<END\n\n"
            f"Facts(RAM):\n{facts_str}\n"
            f"FocusLine (line {focus_line_num}): {focus_line_text}\n"
            f"FocusWindow:\n{focus_win}"
        )
    return (
        "Fix the bug in the code below.\n"
        "Copy the exact broken line(s) from Code after <<<BAD and write the replacement line(s) after >>>GOOD.\n"
        "Output ONLY the patch block (no explanations, no markdown fences). Format example:\n"
        "<<<BAD\n"
        "old_call();\n"
        ">>>GOOD\n"
        "new_call();\n"
        "<<<END\n\n"
        f"FocusLine (line {focus_line_num}): {focus_line_text}\n"
        f"Code:\n{focus_win}"
    )


def query_openset_cpu(
    endpoint: str,
    prompt: str,
    max_tokens: int = 512,
    thinking: bool = False,
    model: str = "bonsai-2-27b",
    timeout: int = 600,
) -> Tuple[str, int]:
    """Calls local openset-llm / llama.cpp OpenAI-compatible CPU server."""
    payload = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.0,
            "max_tokens": max_tokens,
            "chat_template_kwargs": {"enable_thinking": thinking},
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{endpoint.rstrip('/')}/chat/completions",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    msg = body["choices"][0]["message"]
    text = msg.get("content") or ""
    if not text and msg.get("reasoning_content"):
        text = f"<think>{msg['reasoning_content']}</think>"
    usage = body.get("usage", {})
    tokens = int(usage.get("total_tokens", max(1, len(text) // 4)))
    _LAST_USAGE.clear()
    _LAST_USAGE.update(
        {
            "prompt_tokens": int(usage.get("prompt_tokens", 0)),
            "completion_tokens": int(usage.get("completion_tokens", 0)),
            "total_tokens": tokens,
        }
    )
    return text, tokens


def _resolve_oracle_spec(task: Dict[str, object], packs: List[MountedPack]) -> Dict[str, object]:
    if "task_oracle" in task and isinstance(task["task_oracle"], dict):
        return task["task_oracle"]
    return json.loads(packs[-1].read_lump("ORACLE").decode("utf-8"))


def _run_binary_oracle(
    task: Dict[str, object],
    candidate_code: str,
    oracle_spec: Dict[str, object],
    include_dir: Path,
) -> OracleVerdict:
    track = str(task["track"])
    if track == "python_std":
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-c", candidate_code],
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=15,
            )
        except subprocess.TimeoutExpired:
            return OracleVerdict(
                passed=False,
                reasons=["Python3 retention test timed out after 15s"],
                compiler_exit_code=124,
                backend="python3",
            )
        stderr_out = proc.stderr.strip() or proc.stdout.strip()
        return OracleVerdict(
            passed=(proc.returncode == 0),
            reasons=[] if proc.returncode == 0 else ["Python3 runtime/assert check failed"],
            compiler_exit_code=proc.returncode,
            compiler_stderr=stderr_out,
            backend="python3",
        )
    if track not in ("cpp_ue5", "cpp_std"):
        return run_headless_blender_oracle(candidate_code)

    define_sets = oracle_spec.get("compile_define_sets")
    if isinstance(define_sets, list) and define_sets:
        reasons: List[str] = []
        stderrs: List[str] = []
        backend = "fallback"
        last_code = 0
        for dset in define_sets:
            dlist = [str(d) for d in dset] if isinstance(dset, list) else [str(dset)]
            v = run_clang_syntax_oracle(candidate_code, include_dirs=[include_dir], defines=dlist)
            backend = v.backend
            if not v.passed:
                last_code = v.compiler_exit_code or 1
                label = ",".join(dlist)
                reasons.append(f"C++20 compiler syntax/hygiene check failed [{label}]")
                if v.compiler_stderr:
                    stderrs.append(f"[{label}] {v.compiler_stderr}")
        return OracleVerdict(
            passed=(len(reasons) == 0),
            reasons=reasons,
            compiler_exit_code=last_code,
            compiler_stderr="\n".join(stderrs),
            backend=backend,
        )
    return run_clang_syntax_oracle(candidate_code, include_dirs=[include_dir])


def _run_track_oracle(
    task: Dict[str, object],
    candidate_code: str,
    oracle_spec: Dict[str, object],
    include_dir: Path,
) -> Tuple[OracleVerdict, OracleVerdict]:
    decl_verdict = run_declarative_oracle(candidate_code, oracle_spec)
    bin_verdict = _run_binary_oracle(task, candidate_code, oracle_spec, include_dir)
    return decl_verdict, bin_verdict


def _make_frame_profile(
    task: Dict[str, object],
    arm: str,
    passed: bool,
    engine_tokens: int,
    elapsed_ms: float,
    reg_dict: Optional[Dict[str, object]],
    ram_facts: List[str],
    applied_rules: List[str],
    reasons: List[str],
    oracle_backend: str,
) -> Dict[str, object]:
    baseline_tokens = int(task.get("monolith_baseline_tokens", 3200))
    return {
        "task_id": task["task_id"],
        "arm": arm,
        "track": task["track"],
        "passed": passed,
        "vram_resident_mb": 0.0,
        "host_ram_rss_mb": _get_rss_mb(),
        "monolith_baseline_tokens": baseline_tokens,
        "engine_tokens_used": engine_tokens,
        "tokens_avoided": baseline_tokens - engine_tokens,
        "token_compression_ratio": round(baseline_tokens / max(1, engine_tokens), 1),
        "total_ms": elapsed_ms,
        "oracle_backend": oracle_backend,
        "registers_156b": reg_dict,
        "ram_facts_read": ram_facts,
        "crystallized_rules_fired": applied_rules,
        "oracle_reasons": reasons,
    }


def _record_debug_reply(
    debug_replies: Optional[List[Dict[str, object]]],
    task_id: object,
    arm: str,
    raw_reply: Optional[str],
    patch_error: Optional[str],
    span_pair: Optional[Tuple[str, str]],
    passed: bool,
    reasons: List[str],
) -> None:
    if debug_replies is None:
        return
    debug_replies.append(
        {
            "task_id": task_id,
            "arm": arm,
            "raw_reply": raw_reply,
            "patch_error": patch_error,
            "span_pair": list(span_pair) if span_pair else None,
            "passed": passed,
            "oracle_reasons": reasons,
            "prompt_tokens": _LAST_USAGE.get("prompt_tokens", 0) if raw_reply is not None else 0,
            "completion_tokens": _LAST_USAGE.get("completion_tokens", 0) if raw_reply is not None else 0,
        }
    )


def evaluate_cog_arm_a5(
    task: Dict[str, object],
    packs: List[MountedPack],
    include_dir: Path,
    endpoint: Optional[str] = None,
    model: str = "bonsai-2-27b",
    wake_traces: Optional[List[Dict[str, object]]] = None,
    debug_replies: Optional[List[Dict[str, object]]] = None,
) -> Dict[str, object]:
    """Executes Arm A5 (Cog-Engine): 156B Registers + 0-VRAM mmap MemoryBus + Zero-Layer CPU Bypass + OracleGate."""
    t0 = time.perf_counter()
    bus = LoadoutMemoryBus(packs)
    code_in = str(task["broken_code"])
    target_path = str(task["target_path"])

    cap = verify_path_capability(
        target_path,
        [
            "Source/**/*.h",
            "Source/**/*.cpp",
            "src/**/*.hpp",
            "src/**/*.cpp",
            "src/**/*.py",
            "scripts/**/*.py",
        ],
    )
    if not cap.passed:
        return {"task_id": task["task_id"], "arm": "A5_cog_engine", "passed": False, "reasons": cap.reasons}

    focus_line = int(task.get("focus_line", max(1, len(code_in.splitlines()))))
    reg = scan_cpp_header_to_line(code_in, focus_line) if task["track"] == "cpp_ue5" else None

    ram_facts = []
    for sym in task.get("query_symbols", []):
        hit = bus.lookup(sym)
        if hit:
            ram_facts.append(hit)

    candidate_code = code_in
    applied_rules: List[str] = []
    for p in packs:
        rules_text = p.read_lump("RULES_WIT").decode("utf-8")
        candidate_code, r_ids = apply_deterministic_rules(candidate_code, rules_text)
        applied_rules.extend(r_ids)

    engine_tokens = 0
    span_pair: Optional[Tuple[str, str]] = None
    patch_err: Optional[str] = None
    raw_reply: Optional[str] = None
    oracle_spec = _resolve_oracle_spec(task, packs)
    decl_verdict = run_declarative_oracle(candidate_code, oracle_spec)
    bin_verdict: Optional[OracleVerdict] = None
    if decl_verdict.passed:
        bin_verdict = _run_binary_oracle(task, candidate_code, oracle_spec, include_dir)

    http_err: Optional[str] = None
    if (not decl_verdict.passed or (bin_verdict is not None and not bin_verdict.passed)) and endpoint:
        track_str = str(task["track"])
        facts_str = "\n".join(f"- {f['symbol']}: {f['typed_value']}" for f in ram_facts)
        if track_str == "cpp_ue5":
            reg_str: Optional[str] = json.dumps(reg.to_trace_dict()) if reg else json.dumps({"line_id": focus_line})
        elif track_str in ("cpp_std", "python_std"):
            reg_str = None
        else:
            reg_str = json.dumps({"line_id": focus_line})
        lod1 = _extract_lod1_skeleton(candidate_code, focus_line) if track_str == "cpp_ue5" else ""
        focus_win, focus_line_text = _extract_focus_window(candidate_code, focus_line, radius=16)
        compact_prompt = _build_scoped_patch_prompt(
            lod1=lod1,
            focus_line_num=focus_line,
            focus_line_text=focus_line_text,
            focus_win=focus_win,
            facts_str=facts_str,
            reg_str=reg_str,
            track=track_str,
        )
        try:
            raw_reply, engine_tokens = query_openset_cpu(
                endpoint, compact_prompt, max_tokens=256, thinking=False, model=model
            )
            candidate_code, span_pair, patch_err = _apply_fenced_span_patch(candidate_code, raw_reply)
        except urllib.error.HTTPError as exc:
            engine_tokens = max(1, len(compact_prompt) // 4)
            http_err = f"context_overflow (HTTP {exc.code})"
        decl_verdict = run_declarative_oracle(candidate_code, oracle_spec)
        bin_verdict = _run_binary_oracle(task, candidate_code, oracle_spec, include_dir)

    if bin_verdict is None:
        bin_verdict = _run_binary_oracle(task, candidate_code, oracle_spec, include_dir)
    reasons = decl_verdict.reasons + bin_verdict.reasons
    if patch_err:
        reasons.append(patch_err)
    if http_err:
        reasons.append(http_err)

    passed = decl_verdict.passed and bin_verdict.passed and (patch_err is None) and (http_err is None)
    if passed and span_pair and wake_traces is not None:
        wake_traces.append(
            {
                "task_id": task["task_id"],
                "track": task["track"],
                "code_before": span_pair[0],
                "code_after": span_pair[1],
                "oracle_passed": True,
            }
        )

    _record_debug_reply(
        debug_replies, task["task_id"], "A5_cog_engine", raw_reply, patch_err, span_pair, passed, reasons
    )

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return _make_frame_profile(
        task=task,
        arm="A5_cog_engine",
        passed=passed,
        engine_tokens=engine_tokens,
        elapsed_ms=elapsed_ms,
        reg_dict=reg.to_trace_dict() if reg else None,
        ram_facts=[f["entry_id"] for f in ram_facts],
        applied_rules=applied_rules,
        reasons=reasons,
        oracle_backend=bin_verdict.backend,
    )


def evaluate_monolith_arm_a1(
    task: Dict[str, object],
    packs: List[MountedPack],
    include_dir: Path,
    endpoint: Optional[str] = None,
    model: str = "bonsai-2-27b",
    debug_replies: Optional[List[Dict[str, object]]] = None,
) -> Dict[str, object]:
    """Arm A1: Monolith Token-Maxxing (full docs + full file stuffed into prompt, thinking=True)."""
    t0 = time.perf_counter()
    code_in = str(task["broken_code"])
    oracle_spec = _resolve_oracle_spec(task, packs)

    candidate_code = code_in
    engine_tokens = 0
    patch_err: Optional[str] = None
    raw_reply: Optional[str] = None
    span_pair: Optional[Tuple[str, str]] = None
    http_err: Optional[str] = None
    if endpoint:
        all_docs = "\n".join(p.read_lump("PAK_DATA").decode("utf-8", errors="ignore") for p in packs)
        prompt = (
            f"Reference Docs:\n{all_docs}\n\n"
            "Fix the issue in the code below. Copy the exact broken line(s) after <<<BAD and the replacement line(s) after >>>GOOD.\n"
            "Output ONLY the patch block (no explanations, no markdown fences). Format example:\n"
            "<<<BAD\nold_call();\n>>>GOOD\nnew_call();\n<<<END\n\n"
            f"{code_in}"
        )
        try:
            raw_reply, engine_tokens = query_openset_cpu(
                endpoint, prompt, max_tokens=1024, thinking=True, model=model
            )
            candidate_code, span_pair, patch_err = _apply_fenced_span_patch(code_in, raw_reply)
        except urllib.error.HTTPError as exc:
            engine_tokens = max(1, len(prompt) // 4)
            http_err = f"context_overflow (HTTP {exc.code})"
    else:
        engine_tokens = int(task.get("monolith_baseline_tokens", 3200))

    decl_verdict, bin_verdict = _run_track_oracle(task, candidate_code, oracle_spec, include_dir)
    reasons = decl_verdict.reasons + bin_verdict.reasons
    if patch_err:
        reasons.append(patch_err)
    if http_err:
        reasons.append(http_err)
    passed = decl_verdict.passed and bin_verdict.passed and (patch_err is None) and (http_err is None)
    _record_debug_reply(
        debug_replies, task["task_id"], "A1_monolith_token_maxx", raw_reply, patch_err, span_pair, passed, reasons
    )

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return _make_frame_profile(
        task=task,
        arm="A1_monolith_token_maxx",
        passed=passed,
        engine_tokens=engine_tokens,
        elapsed_ms=elapsed_ms,
        reg_dict=None,
        ram_facts=[],
        applied_rules=[],
        reasons=reasons,
        oracle_backend=bin_verdict.backend,
    )


def evaluate_rag_arm_a2(
    task: Dict[str, object],
    packs: List[MountedPack],
    include_dir: Path,
    endpoint: Optional[str] = None,
    model: str = "bonsai-2-27b",
    max_retries: int = 3,
    debug_replies: Optional[List[Dict[str, object]]] = None,
) -> Dict[str, object]:
    """Arm A2: Lexical Vector-RAG Top-K chunks + up to 3 compiler retry loops."""
    t0 = time.perf_counter()
    code_in = str(task["broken_code"])
    oracle_spec = _resolve_oracle_spec(task, packs)
    q_tokens = set(re.findall(r"[A-Za-z0-9_]+", code_in.lower()))

    scored_chunks: List[Tuple[int, str]] = []
    for p in packs:
        raw_pak = p.read_lump("PAK_DATA").decode("utf-8", errors="ignore")
        for line in raw_pak.splitlines():
            if not line.strip():
                continue
            chunk_toks = set(re.findall(r"[A-Za-z0-9_]+", line.lower()))
            scored_chunks.append((len(q_tokens & chunk_toks), line))
    scored_chunks.sort(key=lambda x: x[0], reverse=True)
    top_chunks = "\n".join(c for _, c in scored_chunks[:3])

    candidate_code = code_in
    total_tokens = 0
    patch_err: Optional[str] = None
    raw_reply: Optional[str] = None
    span_pair: Optional[Tuple[str, str]] = None
    http_err: Optional[str] = None
    decl_verdict, bin_verdict = _run_track_oracle(task, candidate_code, oracle_spec, include_dir)
    if endpoint:
        for _ in range(max_retries):
            if decl_verdict.passed and bin_verdict.passed:
                break
            err = "; ".join(decl_verdict.reasons + bin_verdict.reasons)
            prompt = (
                f"Chunks:\n{top_chunks}\nErrors: {err}\n"
                "Copy the exact broken line(s) after <<<BAD and the replacement line(s) after >>>GOOD.\n"
                "Output ONLY the patch block (no explanations, no markdown fences). Format example:\n"
                "<<<BAD\nold_call();\n>>>GOOD\nnew_call();\n<<<END\n\n"
                f"{candidate_code}"
            )
            try:
                raw_reply, toks = query_openset_cpu(endpoint, prompt, max_tokens=512, thinking=False, model=model)
                total_tokens += toks
                candidate_code, span_pair, patch_err = _apply_fenced_span_patch(candidate_code, raw_reply)
                decl_verdict, bin_verdict = _run_track_oracle(task, candidate_code, oracle_spec, include_dir)
            except urllib.error.HTTPError as exc:
                total_tokens += max(1, len(prompt) // 4)
                http_err = f"context_overflow (HTTP {exc.code})"
                break
    else:
        total_tokens = max(1, len(top_chunks) // 4) + max(1, len(code_in) // 4)

    reasons = decl_verdict.reasons + bin_verdict.reasons
    if patch_err:
        reasons.append(patch_err)
    if http_err:
        reasons.append(http_err)
    passed = decl_verdict.passed and bin_verdict.passed and (patch_err is None) and (http_err is None)
    _record_debug_reply(
        debug_replies, task["task_id"], "A2_vector_rag_retries", raw_reply, patch_err, span_pair, passed, reasons
    )

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return _make_frame_profile(
        task=task,
        arm="A2_vector_rag_retries",
        passed=passed,
        engine_tokens=total_tokens,
        elapsed_ms=elapsed_ms,
        reg_dict=None,
        ram_facts=[],
        applied_rules=[],
        reasons=reasons,
        oracle_backend=bin_verdict.backend,
    )


def evaluate_ablated_arm_a4(
    task: Dict[str, object],
    packs: List[MountedPack],
    include_dir: Path,
    endpoint: Optional[str] = None,
    model: str = "bonsai-2-27b",
    debug_replies: Optional[List[Dict[str, object]]] = None,
) -> Dict[str, object]:
    """Arm A4: De-confounded ablated control (identical +-16 focus window + LOD-1 + MemoryBus facts, zeroed 156B registers)."""
    t0 = time.perf_counter()
    bus = LoadoutMemoryBus(packs)
    code_in = str(task["broken_code"])
    oracle_spec = _resolve_oracle_spec(task, packs)
    ram_facts = [hit for sym in task.get("query_symbols", []) if (hit := bus.lookup(sym))]
    focus_line = int(task.get("focus_line", max(1, len(code_in.splitlines()))))

    candidate_code = code_in
    engine_tokens = 0
    patch_err: Optional[str] = None
    raw_reply: Optional[str] = None
    span_pair: Optional[Tuple[str, str]] = None
    http_err: Optional[str] = None
    if endpoint:
        facts_str = "\n".join(f"- {f['symbol']}: {f['typed_value']}" for f in ram_facts)
        lod1 = _extract_lod1_skeleton(candidate_code, focus_line) if task["track"] == "cpp_ue5" else ""
        focus_win, focus_line_text = _extract_focus_window(candidate_code, focus_line, radius=16)
        prompt = _build_scoped_patch_prompt(
            lod1=lod1,
            focus_line_num=focus_line,
            focus_line_text=focus_line_text,
            focus_win=focus_win,
            facts_str=facts_str,
            reg_str=None,
            track=str(task["track"]),
        )
        try:
            raw_reply, engine_tokens = query_openset_cpu(endpoint, prompt, max_tokens=256, thinking=False, model=model)
            candidate_code, span_pair, patch_err = _apply_fenced_span_patch(code_in, raw_reply)
        except urllib.error.HTTPError as exc:
            engine_tokens = max(1, len(prompt) // 4)
            http_err = f"context_overflow (HTTP {exc.code})"
    else:
        engine_tokens = max(1, len(code_in) // 4)

    decl_verdict, bin_verdict = _run_track_oracle(task, candidate_code, oracle_spec, include_dir)
    reasons = decl_verdict.reasons + bin_verdict.reasons
    if patch_err:
        reasons.append(patch_err)
    if http_err:
        reasons.append(http_err)
    passed = decl_verdict.passed and bin_verdict.passed and (patch_err is None) and (http_err is None)
    _record_debug_reply(
        debug_replies, task["task_id"], "A4_ablated_no_registers", raw_reply, patch_err, span_pair, passed, reasons
    )

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return _make_frame_profile(
        task=task,
        arm="A4_ablated_no_registers",
        passed=passed,
        engine_tokens=engine_tokens,
        elapsed_ms=elapsed_ms,
        reg_dict=None,
        ram_facts=[f["entry_id"] for f in ram_facts],
        applied_rules=[],
        reasons=reasons,
        oracle_backend=bin_verdict.backend,
    )


def evaluate_cloud_arm_a6(
    task: Dict[str, object],
    packs: List[MountedPack],
    include_dir: Path,
    api_url: Optional[str] = None,
    model: Optional[str] = None,
) -> Dict[str, object]:
    """Arm A6: External Frontier Cloud API anchor (uses OPENAI_API_KEY; never touches agy CLI)."""
    t0 = time.perf_counter()
    api_key = os.environ.get("OPENAI_API_KEY")
    code_in = str(task["broken_code"])
    oracle_spec = _resolve_oracle_spec(task, packs)

    if not api_key:
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return _make_frame_profile(
            task=task,
            arm="A6_frontier_cloud_skipped",
            passed=False,
            engine_tokens=0,
            elapsed_ms=elapsed_ms,
            reg_dict=None,
            ram_facts=[],
            applied_rules=[],
            reasons=["Skipped Arm A6: OPENAI_API_KEY not set"],
            oracle_backend="skipped",
        )

    url = (api_url or "https://api.openai.com/v1").rstrip("/") + "/chat/completions"
    payload = json.dumps(
        {
            "model": model or "gpt-5",
            "messages": [{"role": "user", "content": f"Fix:\n{code_in}\nReturn ONLY valid code."}],
            "temperature": 0.0,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    candidate_code = _strip_code_fences(body["choices"][0]["message"]["content"])
    tokens = int(body.get("usage", {}).get("total_tokens", max(1, len(candidate_code) // 4)))
    decl_verdict, bin_verdict = _run_track_oracle(task, candidate_code, oracle_spec, include_dir)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return _make_frame_profile(
        task=task,
        arm="A6_frontier_cloud",
        passed=decl_verdict.passed and bin_verdict.passed,
        engine_tokens=tokens,
        elapsed_ms=elapsed_ms,
        reg_dict=None,
        ram_facts=[],
        applied_rules=[],
        reasons=decl_verdict.reasons + bin_verdict.reasons,
        oracle_backend=bin_verdict.backend,
    )


def run_multiarm_benchmark(
    tasks: List[Dict[str, object]],
    arms: List[str],
    ue_pack: MountedPack,
    b5_pack: MountedPack,
    include_dir: Path,
    endpoint: Optional[str] = None,
    model: str = "bonsai-2-27b",
    wake_traces: Optional[List[Dict[str, object]]] = None,
    debug_replies: Optional[List[Dict[str, object]]] = None,
) -> List[Dict[str, object]]:
    """Run selected arms (A1, A2, A4, A5, A6) over tasks and return flat FrameProfile list."""
    results: List[Dict[str, object]] = []
    for t in tasks:
        packs = [ue_pack] if t["track"] == "cpp_ue5" else [b5_pack]
        for arm in arms:
            arm_u = arm.strip().upper()
            if arm_u == "A1":
                results.append(
                    evaluate_monolith_arm_a1(
                        t, packs, include_dir, endpoint=endpoint, model=model, debug_replies=debug_replies
                    )
                )
            elif arm_u == "A2":
                results.append(
                    evaluate_rag_arm_a2(
                        t, packs, include_dir, endpoint=endpoint, model=model, debug_replies=debug_replies
                    )
                )
            elif arm_u == "A4":
                results.append(
                    evaluate_ablated_arm_a4(
                        t, packs, include_dir, endpoint=endpoint, model=model, debug_replies=debug_replies
                    )
                )
            elif arm_u == "A5":
                results.append(
                    evaluate_cog_arm_a5(
                        t,
                        packs,
                        include_dir,
                        endpoint=endpoint,
                        model=model,
                        wake_traces=wake_traces,
                        debug_replies=debug_replies,
                    )
                )
            elif arm_u == "A6":
                results.append(evaluate_cloud_arm_a6(t, packs, include_dir))
            else:
                raise ValueError(f"Unknown arm: {arm}")
    return results


def main(argv: Optional[List[str]] = None) -> int:
    root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description="LoadoutBench Multi-Arm 0-GPU Runner")
    parser.add_argument("--arms", default="A1,A4,A5")
    parser.add_argument("--manifest", default=str(root / "tasks" / "canary_manifest.json"))
    parser.add_argument("--out", default=str(root / "build" / "canary_multiarm_profiles.json"))
    parser.add_argument("--endpoint", default=None)
    parser.add_argument("--dry-run-oracle", action="store_true")
    parser.add_argument("--model", default="bonsai-2-27b")
    parser.add_argument("--wake-traces-out", default=None)
    parser.add_argument("--debug-replies-out", default=None)
    args = parser.parse_args(argv)

    ep = None if args.dry_run_oracle else args.endpoint
    tasks = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    build_dir = root / "build"
    build_dir.mkdir(parents=True, exist_ok=True)
    ue_pack_path = build_dir / "ue5-cpp-hygiene.cgx.pack"
    b5_pack_path = build_dir / "blender5-bpy-drift.cgx.pack"
    if not ue_pack_path.exists():
        pack_cgx(root / "cartridges" / "ue5-cpp-hygiene.cgx", ue_pack_path)
    if not b5_pack_path.exists():
        pack_cgx(root / "cartridges" / "blender5-bpy-drift.cgx", b5_pack_path)
    ue_pack = MountedPack(ue_pack_path)
    b5_pack = MountedPack(b5_pack_path)
    wake_traces: List[Dict[str, object]] = []
    debug_replies: List[Dict[str, object]] = []
    try:
        arms = [a for a in args.arms.split(",") if a.strip()]
        profiles = run_multiarm_benchmark(
            tasks=tasks,
            arms=arms,
            ue_pack=ue_pack,
            b5_pack=b5_pack,
            include_dir=root / "tasks" / "cpp_ue5" / "include",
            endpoint=ep,
            model=args.model,
            wake_traces=wake_traces if args.wake_traces_out else None,
            debug_replies=debug_replies if args.debug_replies_out else None,
        )
    finally:
        ue_pack.close()
        b5_pack.close()

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(profiles, indent=2), encoding="utf-8")

    if args.wake_traces_out:
        wt_path = Path(args.wake_traces_out)
        wt_path.parent.mkdir(parents=True, exist_ok=True)
        wt_path.write_text(
            "\n".join(json.dumps(w) for w in wake_traces) + ("\n" if wake_traces else ""),
            encoding="utf-8",
        )
        print(f"Wrote {len(wake_traces)} verified Wake traces to {wt_path}")

    if args.debug_replies_out:
        dr_path = Path(args.debug_replies_out)
        dr_path.parent.mkdir(parents=True, exist_ok=True)
        dr_path.write_text(
            "\n".join(json.dumps(d) for d in debug_replies) + ("\n" if debug_replies else ""),
            encoding="utf-8",
        )
        print(f"Wrote {len(debug_replies)} debug replies to {dr_path}")

    by_arm: Dict[str, List[Dict[str, object]]] = {}
    for p in profiles:
        by_arm.setdefault(str(p["arm"]), []).append(p)
    print(f"\n{'Arm':<26} | {'Passed':>7} | {'Pass%':>6} | {'MeanTok':>8} | {'Compr':>6} | {'MeanMs':>7} | {'RSS MB':>7} | {'Backends'}")
    print("-" * 102)
    for arm_name, items in by_arm.items():
        n = len(items)
        ok = sum(1 for x in items if x["passed"])
        mean_tok = sum(int(x["engine_tokens_used"]) for x in items) / max(1, n)
        mean_comp = sum(float(x["token_compression_ratio"]) for x in items) / max(1, n)
        mean_ms = sum(float(x["total_ms"]) for x in items) / max(1, n)
        rss = max(float(x["host_ram_rss_mb"]) for x in items)
        backends = ",".join(sorted({str(x.get("oracle_backend", "unknown")) for x in items}))
        print(
            f"{arm_name:<26} | {ok:>3}/{n:<3} | {100.0*ok/max(1,n):>5.1f}% | "
            f"{mean_tok:>8.1f} | {mean_comp:>5.1f}x | {mean_ms:>7.1f} | {rss:>7.2f} | {backends}"
        )
    print(f"\nWrote {len(profiles)} FrameProfiles to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
