"""Off-disk ACID multi-file staging, Hop-0 containment, Redirect closure, and Epoch witness replay."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from cogspec.cog_frame import (
    CONTRACT_VIOLATION_ORACLE_FAILED,
    CONTRACT_VIOLATION_PROTECTED_SINK,
    CONTRACT_VIOLATION_REDIRECT_REQUIRED,
    CogFrame192,
)
from cogspec.graph_csr import DependencyGraphCSR, _crc32_str
from cogspec.oracle_gate import (
    OracleVerdict,
    run_clang_syntax_oracle,
    run_headless_blender_oracle,
    verify_path_capability,
)
from cogspec.register_file import scan_cpp_header_to_line

DEFAULT_TX_ALLOW_GLOBS = [
    "Source/*.h",
    "Source/**/*.h",
    "Source/*.cpp",
    "Source/**/*.cpp",
    "Config/*.ini",
    "Config/**/*.ini",
    "src/*.hpp",
    "src/**/*.hpp",
    "src/*.cpp",
    "src/**/*.cpp",
    "src/*.py",
    "src/**/*.py",
    "scripts/*.py",
    "scripts/**/*.py",
]

_REFLECTED_SYM_RE = re.compile(
    r"(?:UCLASS\([^)]*\)\s*\r?\n\s*class\s+(?:[A-Z0-9_]+_API\s+)?([A-Za-z_][A-Za-z0-9_]*)|"
    r"UPROPERTY\([^)]*\)\s*\r?\n\s*[^\n;]*?\b([A-Za-z_][A-Za-z0-9_]*)\s*(?:=[^;]*)?;|"
    r"UFUNCTION\([^)]*\)\s*\r?\n\s*[^\n;{}]*?\b([A-Za-z_][A-Za-z0-9_]*)\s*\()"
)
_INI_REDIR_RE = re.compile(r'OldName\s*=\s*"([^"]+)"\s*,\s*NewName\s*=\s*"([^"]+)"', flags=re.IGNORECASE)


def _extract_reflected_symbols(cpp_header: str) -> List[str]:
    syms: List[str] = []
    for m in _REFLECTED_SYM_RE.finditer(cpp_header):
        sym = m.group(1) or m.group(2) or m.group(3)
        if sym:
            syms.append(sym)
    return syms


def _apply_span_preserving_eol(original: str, bad_span: str, good_span: str) -> Tuple[str, bool]:
    eol = "\r\n" if "\r\n" in original else "\n"
    norm_orig = original.replace("\r\n", "\n")
    norm_bad = bad_span.replace("\r\n", "\n")
    norm_good = good_span.replace("\r\n", "\n")

    if norm_bad in norm_orig:
        updated = norm_orig.replace(norm_bad, norm_good, 1)
        return updated.replace("\n", eol), True

    bad_lines = [ln.strip() for ln in norm_bad.splitlines() if ln.strip()]
    if not bad_lines:
        return original, False
    src_lines = norm_orig.splitlines()
    n_bad = len(bad_lines)
    for i in range(0, len(src_lines) - n_bad + 1):
        if [src_lines[i + k].strip() for k in range(n_bad)] == bad_lines:
            lead = src_lines[i][: len(src_lines[i]) - len(src_lines[i].lstrip())]
            rep_lines: List[str] = []
            for gl in norm_good.splitlines():
                gs = gl.strip()
                if not gs:
                    rep_lines.append("")
                elif gs.startswith("#"):
                    rep_lines.append(gs)
                else:
                    rep_lines.append(f"{lead}{gs}")
            new_lines = src_lines[:i] + rep_lines + src_lines[i + n_bad :]
            tail = "\n" if norm_orig.endswith("\n") else ""
            return ("\n".join(new_lines) + tail).replace("\n", eol), True

    return original, False


def _atomic_write_bytes(target_path: Path, data: bytes) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".cogtx_", dir=str(target_path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def apply_verified_tx(
    workspace_root: Path,
    patches: List[Dict[str, str]],
    graph: DependencyGraphCSR,
    verify_target: Optional[str] = None,
    include_dirs: Optional[List[Path]] = None,
    oracle_epoch_crc: int = 0,
    allow_globs: Optional[List[str]] = None,
    tx_generation_id: int = 1,
) -> Dict[str, object]:
    """ACID Copy-on-Write multi-file span transaction with Hop-0 & CoreRedirects enforcement."""
    globs = allow_globs or DEFAULT_TX_ALLOW_GLOBS
    staged: Dict[str, str] = {}
    originals: Dict[str, str] = {}
    violation_mask = 0
    no_op_count = 0
    reasons: List[str] = []

    # 1. Capability check + off-disk staging (0 disk writes)
    for p in patches:
        rel = str(p["target_path"]).replace("\\", "/").lstrip("/")
        cap = verify_path_capability(rel, globs)
        if not cap.passed:
            violation_mask |= CONTRACT_VIOLATION_PROTECTED_SINK
            reasons.extend(cap.reasons)
            continue
        abs_path = workspace_root / rel
        if rel not in originals:
            if abs_path.exists():
                originals[rel] = abs_path.read_bytes().decode("utf-8")
            else:
                originals[rel] = ""
            staged[rel] = originals[rel]

        bad_span = str(p.get("bad_span", ""))
        good_span = str(p.get("good_span", ""))
        if not bad_span and staged[rel] == "":
            staged[rel] = good_span
        else:
            updated, ok = _apply_span_preserving_eol(staged[rel], bad_span, good_span)
            if not ok:
                no_op_count += 1
                reasons.append(f"patch_apply_no_op:{rel}")
            else:
                staged[rel] = updated

    # Inspect focus line for CogFrame192
    focus_rel = next(iter(staged.keys()), "")
    reg = None
    inbound_code = 0
    opaque_assets = 0
    if focus_rel.lower().endswith((".h", ".hpp")) and focus_rel in originals:
        reg = scan_cpp_header_to_line(originals[focus_rel], max(1, len(originals[focus_rel].splitlines())))
        for sym in _extract_reflected_symbols(originals[focus_rel]):
            c_ref, a_ref = graph.count_inbound_refs(sym)
            inbound_code += c_ref
            opaque_assets += a_ref

    def _abort(verdict_backend: str = "tx_guard", hop: int = 0) -> Dict[str, object]:
        frame = (
            CogFrame192.from_v1_register_file(
                reg,
                inbound_code_refs=inbound_code,
                opaque_asset_refs=opaque_assets,
                contract_violation_mask=violation_mask,
                oracle_epoch_crc=oracle_epoch_crc,
                tx_generation_id=tx_generation_id,
                blast_radius_hop=hop,
            )
            if reg is not None
            else CogFrame192(
                inbound_code_refs=inbound_code,
                opaque_asset_refs=opaque_assets,
                contract_violation_mask=violation_mask,
                oracle_epoch_crc=oracle_epoch_crc,
                tx_generation_id=tx_generation_id,
                blast_radius_hop=hop,
            )
        )
        frame.patch_no_op_count = no_op_count
        return {
            "committed": False,
            "tx_generation_id": tx_generation_id,
            "blast_radius_hop": hop,
            "affected_downstream": [],
            "cog_frame_192": frame.to_trace_dict(),
            "frame_bytes_hex": frame.pack_192b().hex(),
            "oracle_backend": verdict_backend,
            "reasons": reasons,
        }

    if violation_mask or no_op_count:
        return _abort()

    # 2. Blast-Radius & Mandatory CoreRedirects Closure Check
    blast_hop = 0
    affected_downstream: List[str] = []
    staged_redirects: Set[Tuple[str, str]] = set()
    for rel, content in staged.items():
        if rel.lower().endswith(".ini"):
            for old_s, new_s in _INI_REDIR_RE.findall(content):
                staged_redirects.add((old_s.rsplit(".", 1)[-1], new_s.rsplit(".", 1)[-1]))

    for rel, new_text in staged.items():
        low = rel.lower()
        if low.endswith(".cpp"):
            # Internal .cpp body edit: Hop-0 Wave Termination unless .h interface_hash changed
            continue
        if low.endswith((".h", ".hpp")):
            old_iface = graph.get_interface_hash(rel)
            new_iface = _crc32_str("\n".join(ln.strip() for ln in new_text.splitlines() if ln.strip()))
            if old_iface != new_iface:
                old_syms = _extract_reflected_symbols(originals[rel])
                new_syms = set(_extract_reflected_symbols(new_text))
                removed_or_renamed = [s for s in old_syms if s not in new_syms]
                added_syms = [s for s in new_syms if s not in old_syms]
                for old_s in removed_or_renamed:
                    c_ref, a_ref = graph.count_inbound_refs(old_s)
                    inbound_code = max(inbound_code, c_ref)
                    opaque_assets = max(opaque_assets, a_ref)
                    chain = graph.walk_chain(old_s, hop_limit=2, direction="downstream")
                    affected_downstream.extend(chain["downstream_artifacts"])  # type: ignore[arg-type]
                    blast_hop = max(blast_hop, 1 if affected_downstream else 0)
                    if a_ref > 0:
                        matched = any(
                            old_s == r_old and (not added_syms or r_new in added_syms)
                            for r_old, r_new in staged_redirects
                        ) or graph.has_redirect(old_s)
                        if not matched:
                            violation_mask |= CONTRACT_VIOLATION_REDIRECT_REQUIRED
                            reasons.append(
                                f"CONTRACT_REDIRECT_REQUIRED: symbol '{old_s}' has {a_ref} opaque .uasset refs "
                                "and no matching [CoreRedirects] entry in staged transaction"
                            )

    if violation_mask:
        return _abort(hop=max(1, blast_hop))

    # 3. Shadow-dir OracleGate Verification (0 disk writes to workspace_root)
    verdict = OracleVerdict(passed=True, backend="none")
    with tempfile.TemporaryDirectory() as shadow:
        shadow_root = Path(shadow)
        for p in workspace_root.rglob("*"):
            if p.is_file() and not any(part in (".git", ".venv", "__pycache__", "build") for part in p.parts):
                rel = p.relative_to(workspace_root).as_posix()
                dest = shadow_root / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, dest)
        for rel, content in staged.items():
            dest = shadow_root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content.encode("utf-8"))

        target_rel = verify_target or focus_rel
        t_low = target_rel.lower()
        shadow_target = shadow_root / target_rel
        inc_list = [shadow_root] + [shadow_root / "Source", shadow_root / "Source" / "GameSample"]
        for d in include_dirs or []:
            inc_list.append(d)

        if t_low.endswith((".h", ".hpp", ".cpp")):
            verdict = run_clang_syntax_oracle(shadow_target.read_text(encoding="utf-8"), include_dirs=inc_list)
        elif t_low.endswith(".py"):
            txt = shadow_target.read_text(encoding="utf-8")
            if "import bpy" in txt:
                verdict = run_headless_blender_oracle(txt)
            else:
                proc = subprocess.run(
                    [sys.executable, "-I", str(shadow_target)],
                    capture_output=True,
                    text=True,
                    stdin=subprocess.DEVNULL,
                    timeout=15,
                )
                verdict = OracleVerdict(
                    passed=(proc.returncode == 0),
                    reasons=[] if proc.returncode == 0 else ["Python3 check failed"],
                    compiler_exit_code=proc.returncode,
                    compiler_stderr=proc.stderr.strip() or proc.stdout.strip(),
                    backend="python3",
                )

    if not verdict.passed:
        violation_mask |= CONTRACT_VIOLATION_ORACLE_FAILED
        reasons.extend(verdict.reasons)
        if verdict.compiler_stderr:
            reasons.append(verdict.compiler_stderr)
        return _abort(verdict_backend=verdict.backend, hop=blast_hop)

    # 4. Atomic Commit & Incremental Graph Update
    for rel, content in staged.items():
        _atomic_write_bytes(workspace_root / rel, content.encode("utf-8"))
    graph.index_workspace(workspace_root, incremental=True)

    frame = (
        CogFrame192.from_v1_register_file(
            reg,
            inbound_code_refs=inbound_code,
            opaque_asset_refs=opaque_assets,
            contract_violation_mask=0,
            oracle_epoch_crc=oracle_epoch_crc,
            tx_generation_id=tx_generation_id,
            blast_radius_hop=blast_hop,
        )
        if reg is not None
        else CogFrame192(
            inbound_code_refs=inbound_code,
            opaque_asset_refs=opaque_assets,
            contract_violation_mask=0,
            oracle_epoch_crc=oracle_epoch_crc,
            tx_generation_id=tx_generation_id,
            blast_radius_hop=blast_hop,
        )
    )
    return {
        "committed": True,
        "tx_generation_id": tx_generation_id,
        "blast_radius_hop": blast_hop,
        "affected_downstream": sorted(set(affected_downstream)),
        "cog_frame_192": frame.to_trace_dict(),
        "frame_bytes_hex": frame.pack_192b().hex(),
        "oracle_backend": verdict.backend,
        "reasons": [],
    }


def replay_witnesses_on_epoch_change(
    rules_path: Path,
    quarantine_path: Path,
    old_epoch_crc: int,
    new_epoch_crc: int,
    verifier_fn: Callable[[Dict[str, object]], bool],
) -> Dict[str, object]:
    """Replays rule counterfactual witnesses on toolchain-epoch change and auto-quarantines failures."""
    if old_epoch_crc == new_epoch_crc:
        return {"epoch_changed": False, "kept": 0, "quarantined": 0, "quarantined_ids": []}

    records = [
        json.loads(ln)
        for ln in rules_path.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    kept: List[Dict[str, object]] = []
    quarantined: List[Dict[str, object]] = []

    for rec in records:
        if verifier_fn(rec):
            rec["oracle_epoch_crc"] = new_epoch_crc
            kept.append(rec)
        else:
            rec["quarantined_epoch_crc"] = new_epoch_crc
            quarantined.append(rec)

    rules_path.write_text(
        "\n".join(json.dumps(r) for r in kept) + ("\n" if kept else ""),
        encoding="utf-8",
    )
    quarantine_path.parent.mkdir(parents=True, exist_ok=True)
    quarantine_path.write_text(
        "\n".join(json.dumps(r) for r in quarantined) + ("\n" if quarantined else ""),
        encoding="utf-8",
    )
    return {
        "epoch_changed": True,
        "old_epoch_crc": old_epoch_crc,
        "new_epoch_crc": new_epoch_crc,
        "kept": len(kept),
        "quarantined": len(quarantined),
        "quarantined_ids": [r.get("rule_id") for r in quarantined],
    }
