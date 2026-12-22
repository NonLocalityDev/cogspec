"""3-table incremental DependencyGraphCSR, Dark-Edge detector, and read-only .uasset lens."""
from __future__ import annotations

import hashlib
import json
import re
import struct
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

UASSET_PACKAGE_MAGIC = 0x9E2A83C1

_CPP_CLASS_RE = re.compile(r"\b(class|struct)\s+(?:[A-Z0-9_]+_API\s+)?([A-Za-z_][A-Za-z0-9_]*)")
_CPP_INCLUDE_RE = re.compile(r'^\s*#include\s+"([^"]+)"', re.MULTILINE)
_CPP_FUNC_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)::([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_CPP_UPROP_RE = re.compile(r"UPROPERTY\([^)]*\)\s*\r?\n\s*[^\n;]*?\b([A-Za-z_][A-Za-z0-9_]*)\s*(?:=[^;]*)?;")
_CPP_UFUNC_RE = re.compile(r"UFUNCTION\([^)]*\)\s*\r?\n\s*[^\n;{}]*?\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_PY_DEF_RE = re.compile(r"^\s*(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)", re.MULTILINE)
_PY_IMPORT_RE = re.compile(r"^\s*(?:from\s+([A-Za-z0-9_.]+)\s+import|import\s+([A-Za-z0-9_.]+))", re.MULTILINE)
_INI_REDIR_RE = re.compile(
    r'OldName\s*=\s*"([^"]+)"\s*,\s*NewName\s*=\s*"([^"]+)"',
    flags=re.IGNORECASE,
)

PVS_CPP_UE5 = 1 << 0
PVS_BLENDER = 1 << 1
PVS_PYTHON = 1 << 2
PVS_CONFIG_INI = 1 << 3
PVS_UASSET = 1 << 4


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _crc32_str(text: str) -> str:
    return f"0x{zlib.crc32(text.encode('utf-8')) & 0xFFFFFFFF:08x}"


def _scip_parse_symbol(scip_sym: str) -> Tuple[str, str]:
    tail = scip_sym.rsplit(" ", 1)[-1]
    tokens: List[str] = []
    for part in re.split(r"[/\.#]+", tail):
        if not part:
            continue
        cleaned = re.sub(r"\(.*$", "", part)
        cleaned = re.sub(r"[^A-Za-z0-9_]", "", cleaned)
        if cleaned:
            tokens.append(cleaned)
    if not tokens:
        return "", ""
    short = tokens[-1]
    qualified = f"{tokens[-2]}::{tokens[-1]}" if len(tokens) >= 2 else short
    return short, qualified


def _pvs_for_path(rel_path: str) -> int:
    low = rel_path.lower()
    if low.endswith((".h", ".hpp", ".cpp")):
        return PVS_CPP_UE5
    if low.endswith(".ini"):
        return PVS_CONFIG_INI
    if low.endswith(".uasset"):
        return PVS_UASSET
    if "blender" in low:
        return PVS_BLENDER
    if low.endswith(".py"):
        return PVS_PYTHON
    return 0


def build_synthetic_uasset_bytes(
    script_imports: List[str],
    game_imports: Optional[List[str]] = None,
) -> bytes:
    """Builds a minimal valid little-endian 0x9E2A83C1 binary .uasset header with NameMap + ImportMap."""
    names = list(dict.fromkeys(list(script_imports) + list(game_imports or [])))
    name_to_idx = {n: i for i, n in enumerate(names)}

    name_buf = bytearray()
    for n in names:
        enc = n.encode("utf-8")
        name_buf.extend(struct.pack("<H", len(enc)))
        name_buf.extend(enc)

    imp_entries: List[Tuple[int, int]] = []  # (name_idx, is_script)
    for n in script_imports:
        imp_entries.append((name_to_idx[n], 1))
    for n in (game_imports or []):
        imp_entries.append((name_to_idx[n], 0))

    imp_buf = bytearray()
    for idx, is_script in imp_entries:
        imp_buf.extend(struct.pack("<II", idx, is_script))

    header_size = 24
    name_offset = header_size
    import_offset = name_offset + len(name_buf)
    header = struct.pack(
        "<IIIIII",
        UASSET_PACKAGE_MAGIC,
        len(names),
        name_offset,
        len(imp_entries),
        import_offset,
        0,
    )
    return bytes(header) + bytes(name_buf) + bytes(imp_buf)


def inspect_uasset_readonly(path: Path) -> Dict[str, object]:
    """Zero-import read-only .uasset perimeter lens (< 5 ms, 0 bytes mutated)."""
    t0 = time.perf_counter()
    raw = path.read_bytes()
    sha_before = _sha256_bytes(raw)
    if len(raw) < 24:
        raise ValueError(f"Truncated .uasset header: {path}")
    magic, name_count, name_off, imp_count, imp_off, _ = struct.unpack("<IIIIII", raw[:24])
    if magic != UASSET_PACKAGE_MAGIC:
        raise ValueError(f"Invalid .uasset magic {magic:#x} in {path}")

    names: List[str] = []
    cur = name_off
    for _ in range(name_count):
        slen = struct.unpack("<H", raw[cur : cur + 2])[0]
        cur += 2
        names.append(raw[cur : cur + slen].decode("utf-8"))
        cur += slen

    script_imports: List[str] = []
    game_imports: List[str] = []
    icur = imp_off
    for _ in range(imp_count):
        n_idx, is_script = struct.unpack("<II", raw[icur : icur + 8])
        icur += 8
        sym = names[n_idx]
        if is_script:
            script_imports.append(sym)
        else:
            game_imports.append(sym)

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return {
        "path": str(path),
        "magic": f"0x{magic:08x}",
        "name_count": name_count,
        "import_count": imp_count,
        "script_imports": script_imports,
        "game_imports": game_imports,
        "elapsed_ms": elapsed_ms,
        "sha256": sha_before,
        "mutated_bytes": 0,
    }


@dataclass
class DependencyGraphCSR:
    """Lean 3-table dependency graph: Defines, References, Transforms + PVS masks + Dark Edges."""

    defines: List[Dict[str, str]] = field(default_factory=list)
    references: List[Dict[str, str]] = field(default_factory=list)
    transforms: List[Dict[str, str]] = field(default_factory=list)
    pvs_masks: Dict[str, int] = field(default_factory=dict)
    dark_edges: List[Dict[str, str]] = field(default_factory=list)
    file_index: Dict[str, Dict[str, object]] = field(default_factory=dict)  # rel_path -> {mtime_ns, sha256}

    def _clear_artifact(self, rel_path: str) -> None:
        self.defines = [d for d in self.defines if d["artifact_id"] != rel_path]
        self.references = [r for r in self.references if r["artifact_id"] != rel_path]
        self.transforms = [t for t in self.transforms if t["carrier_artifact_id"] != rel_path]

    def _index_single_file(self, root: Path, path: Path) -> None:
        rel = path.relative_to(root).as_posix()
        raw = path.read_bytes()
        sha = _sha256_bytes(raw)
        stat = path.stat()
        self._clear_artifact(rel)
        self.pvs_masks[rel] = _pvs_for_path(rel)
        self.file_index[rel] = {"mtime_ns": stat.st_mtime_ns, "sha256": sha}

        low = rel.lower()
        if low.endswith(".uasset"):
            info = inspect_uasset_readonly(path)
            for sym in info["script_imports"]:  # type: ignore[attr-defined]
                short = str(sym).rsplit(".", 1)[-1].rsplit("/", 1)[-1]
                self.references.append(
                    {
                        "artifact_id": rel,
                        "symbol_id": short,
                        "locus": f"{rel}:ImportMap",
                        "contract_hash": _crc32_str(str(sym)),
                    }
                )
            return

        text = raw.decode("utf-8", errors="ignore")
        if low.endswith((".h", ".hpp")):
            norm_iface = "\n".join(ln.strip() for ln in text.splitlines() if ln.strip())
            iface_hash = _crc32_str(norm_iface)
            for m in _CPP_CLASS_RE.finditer(text):
                cname = m.group(2)
                self.defines.append(
                    {
                        "artifact_id": rel,
                        "symbol_id": cname,
                        "kind_tag": m.group(1),
                        "interface_hash": iface_hash,
                    }
                )
            for m in _CPP_UPROP_RE.finditer(text):
                self.defines.append(
                    {
                        "artifact_id": rel,
                        "symbol_id": m.group(1),
                        "kind_tag": "uproperty",
                        "interface_hash": iface_hash,
                    }
                )
            for m in _CPP_UFUNC_RE.finditer(text):
                self.defines.append(
                    {
                        "artifact_id": rel,
                        "symbol_id": m.group(1),
                        "kind_tag": "ufunction",
                        "interface_hash": iface_hash,
                    }
                )
            for inc in _CPP_INCLUDE_RE.findall(text):
                self.references.append(
                    {
                        "artifact_id": rel,
                        "symbol_id": Path(inc).name,
                        "locus": f"{rel}:include",
                        "contract_hash": _crc32_str(inc),
                    }
                )
        elif low.endswith(".cpp"):
            for inc in _CPP_INCLUDE_RE.findall(text):
                self.references.append(
                    {
                        "artifact_id": rel,
                        "symbol_id": Path(inc).name,
                        "locus": f"{rel}:include",
                        "contract_hash": _crc32_str(inc),
                    }
                )
            for cls_name, fn_name in _CPP_FUNC_RE.findall(text):
                self.references.append(
                    {
                        "artifact_id": rel,
                        "symbol_id": cls_name,
                        "locus": f"{rel}:{cls_name}::{fn_name}",
                        "contract_hash": _crc32_str(f"{cls_name}::{fn_name}"),
                    }
                )
                self.references.append(
                    {
                        "artifact_id": rel,
                        "symbol_id": fn_name,
                        "locus": f"{rel}:{cls_name}::{fn_name}",
                        "contract_hash": _crc32_str(f"{cls_name}::{fn_name}"),
                    }
                )
        elif low.endswith(".ini"):
            for old_s, new_s in _INI_REDIR_RE.findall(text):
                self.transforms.append(
                    {
                        "old_sym": old_s.rsplit(".", 1)[-1],
                        "new_sym": new_s.rsplit(".", 1)[-1],
                        "transform_kind": "CoreRedirect",
                        "carrier_artifact_id": rel,
                    }
                )
        elif low.endswith(".py"):
            py_hash = _crc32_str(text)
            for sym in _PY_DEF_RE.findall(text):
                self.defines.append(
                    {
                        "artifact_id": rel,
                        "symbol_id": sym,
                        "kind_tag": "py_symbol",
                        "interface_hash": py_hash,
                    }
                )
            for mod_a, mod_b in _PY_IMPORT_RE.findall(text):
                mod = mod_a or mod_b
                if mod:
                    self.references.append(
                        {
                            "artifact_id": rel,
                            "symbol_id": mod,
                            "locus": f"{rel}:import",
                            "contract_hash": _crc32_str(mod),
                        }
                    )

    def index_workspace(self, root_path: Path, incremental: bool = True) -> Dict[str, int]:
        exts = {".h", ".hpp", ".cpp", ".ini", ".py", ".uasset"}
        skip = {".git", ".venv", "__pycache__", "build"}
        seen: Set[str] = set()
        reindexed = 0
        skipped = 0

        for p in sorted(root_path.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in exts:
                continue
            if any(part in skip for part in p.parts):
                continue
            rel = p.relative_to(root_path).as_posix()
            seen.add(rel)
            if incremental and rel in self.file_index:
                prev = self.file_index[rel]
                if prev.get("mtime_ns") == p.stat().st_mtime_ns:
                    skipped += 1
                    continue
                if prev.get("sha256") == _sha256_bytes(p.read_bytes()):
                    self.file_index[rel]["mtime_ns"] = p.stat().st_mtime_ns
                    skipped += 1
                    continue
            self._index_single_file(root_path, p)
            reindexed += 1

        removed = [rel for rel in list(self.file_index.keys()) if rel not in seen]
        for rel in removed:
            self._clear_artifact(rel)
            self.file_index.pop(rel, None)
            self.pvs_masks.pop(rel, None)

        return {
            "files_indexed": len(seen),
            "reindexed": reindexed,
            "skipped": skipped,
            "defines": len(self.defines),
            "references": len(self.references),
            "transforms": len(self.transforms),
        }

    def ingest_scip_json(self, scip_path: Path) -> Dict[str, int]:
        # shortcut: expects JSON from 'scip print --json'; add protobuf decoder if binary .scip direct ingest is needed
        data = json.loads(scip_path.read_text(encoding="utf-8"))
        def_keys = {(d["artifact_id"], d.get("qualified_id", d["symbol_id"])) for d in self.defines}
        ref_keys = {(r["artifact_id"], r.get("qualified_id", r["symbol_id"]), r["locus"]) for r in self.references}
        doc_count = 0
        def_added = 0
        ref_added = 0

        for doc in data.get("documents", []):
            rel = str(doc.get("relative_path", "")).replace("\\", "/")
            if not rel:
                continue
            doc_count += 1
            for occ in doc.get("occurrences", []):
                sym = str(occ.get("symbol", "")).strip()
                if not sym or sym.startswith("local "):
                    continue
                short, qual = _scip_parse_symbol(sym)
                if not short:
                    continue
                roles = int(occ.get("symbol_roles", 0))
                rng = occ.get("range")
                line = int(rng[0]) + 1 if isinstance(rng, list) and rng else 1
                if roles & 1:
                    dk = (rel, qual)
                    if dk not in def_keys:
                        self.defines.append(
                            {
                                "artifact_id": rel,
                                "symbol_id": short,
                                "qualified_id": qual,
                                "kind_tag": "scip_def",
                                "interface_hash": _crc32_str(sym),
                            }
                        )
                        def_keys.add(dk)
                        def_added += 1
                else:
                    locus = f"L{line}"
                    rk = (rel, qual, locus)
                    if rk not in ref_keys:
                        self.references.append(
                            {
                                "artifact_id": rel,
                                "symbol_id": short,
                                "qualified_id": qual,
                                "locus": locus,
                                "contract_hash": "scip",
                            }
                        )
                        ref_keys.add(rk)
                        ref_added += 1
            self.pvs_masks[rel] = _pvs_for_path(rel)

        return {"documents": doc_count, "defines_added": def_added, "references_added": ref_added}

    def get_interface_hash(self, artifact_id: str) -> Optional[str]:
        for d in self.defines:
            if d["artifact_id"] == artifact_id:
                return d["interface_hash"]
        return None

    def count_inbound_refs(self, symbol_id: str) -> Tuple[int, int]:
        code_refs = 0
        asset_refs = 0
        for r in self.references:
            if r["symbol_id"] == symbol_id:
                if r["artifact_id"].lower().endswith(".uasset"):
                    asset_refs += 1
                else:
                    code_refs += 1
        return code_refs, asset_refs

    def has_redirect(self, old_sym: str, new_sym: Optional[str] = None) -> bool:
        for t in self.transforms:
            if t["transform_kind"] == "CoreRedirect" and t["old_sym"] == old_sym:
                if new_sym is None or t["new_sym"] == new_sym:
                    return True
        return False

    def detect_dark_edge(self, artifact_a: str, artifact_b: str, reason: str) -> Optional[Dict[str, str]]:
        """Flags Dark Edge (A, B) when co-change/failure links two files with no GRAPH_CSR path."""
        chain = self.walk_chain(artifact_a, hop_limit=2, direction="both")
        connected = set(chain["downstream_artifacts"]) | set(chain["upstream_artifacts"])
        if artifact_b in connected:
            return None
        edge = {"source": artifact_a, "target": artifact_b, "reason": reason}
        if edge not in self.dark_edges:
            self.dark_edges.append(edge)
        return edge

    def walk_chain(
        self,
        symbol_or_path: str,
        hop_limit: int = 2,
        direction: str = "both",
    ) -> Dict[str, object]:
        seed_syms: Set[str] = set()
        seed_artifacts: Set[str] = set()
        is_qual = "::" in symbol_or_path

        if any(d["artifact_id"] == symbol_or_path for d in self.defines) or symbol_or_path in self.file_index:
            seed_artifacts.add(symbol_or_path)
            seed_syms.add(Path(symbol_or_path).name)
            for d in self.defines:
                if d["artifact_id"] == symbol_or_path:
                    seed_syms.add(d["symbol_id"])
        elif is_qual:
            seed_syms.add(symbol_or_path)
            for d in self.defines:
                if d.get("qualified_id") == symbol_or_path:
                    seed_artifacts.add(d["artifact_id"])
        else:
            seed_syms.add(symbol_or_path)
            for d in self.defines:
                if d["symbol_id"] == symbol_or_path:
                    seed_artifacts.add(d["artifact_id"])

        downstream: Set[str] = set()
        upstream: Set[str] = set()
        frontier_syms = set(seed_syms)
        frontier_arts = set(seed_artifacts)

        for _ in range(max(1, hop_limit)):
            next_syms: Set[str] = set()
            if direction in ("downstream", "both"):
                for r in self.references:
                    r_key = r.get("qualified_id") if (is_qual and r.get("qualified_id")) else r["symbol_id"]
                    if r_key in frontier_syms and r["artifact_id"] not in seed_artifacts:
                        downstream.add(r["artifact_id"])
                        for d in self.defines:
                            if d["artifact_id"] == r["artifact_id"]:
                                next_syms.add(d.get("qualified_id", d["symbol_id"]) if is_qual else d["symbol_id"])
                for tr in self.transforms:
                    if tr["old_sym"] in frontier_syms:
                        downstream.add(tr["carrier_artifact_id"])
                        next_syms.add(tr["new_sym"])
            if direction in ("upstream", "both"):
                for r in self.references:
                    if r["artifact_id"] in frontier_arts:
                        r_match = r.get("qualified_id") if (is_qual and r.get("qualified_id")) else r["symbol_id"]
                        for d in self.defines:
                            d_match = d.get("qualified_id") if (is_qual and d.get("qualified_id")) else d["symbol_id"]
                            if d_match == r_match and d["artifact_id"] not in seed_artifacts:
                                upstream.add(d["artifact_id"])
                                next_syms.add(d_match)
            frontier_syms |= next_syms

        return {
            "query": symbol_or_path,
            "hop_limit": hop_limit,
            "direction": direction,
            "symbols": sorted(seed_syms),
            "downstream_artifacts": sorted(downstream),
            "upstream_artifacts": sorted(upstream),
            "transforms": [t for t in self.transforms if t["old_sym"] in seed_syms or t["new_sym"] in seed_syms],
            "dark_edges": list(self.dark_edges),
        }

    def to_csr_bytes(self) -> bytes:
        payload = {
            "defines": self.defines,
            "references": self.references,
            "transforms": self.transforms,
            "pvs_masks": self.pvs_masks,
            "dark_edges": self.dark_edges,
            "file_index": self.file_index,
        }
        return json.dumps(payload, separators=(",", ":")).encode("utf-8")

    @classmethod
    def from_csr_bytes(cls, raw: bytes) -> "DependencyGraphCSR":
        data = json.loads(raw.decode("utf-8"))
        return cls(
            defines=data.get("defines", []),
            references=data.get("references", []),
            transforms=data.get("transforms", []),
            pvs_masks=data.get("pvs_masks", {}),
            dark_edges=data.get("dark_edges", []),
            file_index=data.get("file_index", {}),
        )


def verify_uasset_lens_contract(uasset_paths: List[Path], graph: DependencyGraphCSR) -> Dict[str, object]:
    """Enforces < 5 ms execution, 0 bytes mutated, and >= 95% symbol closure against .h Defines."""
    defined_syms = {d["symbol_id"] for d in graph.defines}
    total_imports = 0
    resolved_imports = 0
    max_ms = 0.0
    total_mutated = 0
    inspections: List[Dict[str, object]] = []

    for upath in uasset_paths:
        before_sha = _sha256_bytes(upath.read_bytes())
        info = inspect_uasset_readonly(upath)
        after_sha = _sha256_bytes(upath.read_bytes())
        if before_sha != after_sha:
            total_mutated += 1
        max_ms = max(max_ms, float(info["elapsed_ms"]))  # type: ignore[arg-type]
        for sym in info["script_imports"]:  # type: ignore[attr-defined]
            short = str(sym).rsplit(".", 1)[-1].rsplit("/", 1)[-1]
            total_imports += 1
            if short in defined_syms:
                resolved_imports += 1
        inspections.append(info)

    closure = (resolved_imports / total_imports) if total_imports else 1.0
    passed = (max_ms < 5.0) and (total_mutated == 0) and (closure >= 0.95)
    return {
        "passed": passed,
        "max_ms": round(max_ms, 3),
        "mutated_bytes": total_mutated,
        "total_imports": total_imports,
        "resolved_imports": resolved_imports,
        "closure_ratio": round(closure, 4),
        "inspections": inspections,
    }
