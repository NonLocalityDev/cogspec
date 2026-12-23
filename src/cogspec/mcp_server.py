"""Stateless-request JSON-RPC 2.0 stdio MCP server (cog-mcp/1.0, MCP-Protocol-Version: 2026-07-28)."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

os.environ.setdefault("CUDA_VISIBLE_DEVICES", "")

from cogspec.auto_index import query_index, sync_workspace_index
from cogspec.cog_frame import (
    ARENA_DEFAULT_BYTES,
    TRUST_ASSISTANT,
    TRUST_TOOL,
    TRUST_USER,
    CogFrame192,
    SessionMemoryArena,
)

_RING_TO_TIER = {"A": TRUST_ASSISTANT, "T": TRUST_TOOL, "U": TRUST_USER}
from cogspec.graph_csr import DependencyGraphCSR, inspect_uasset_readonly
from cogspec.loadout_runner import _extract_focus_window, _extract_lod1_skeleton
from cogspec.register_file import scan_cpp_header_to_line
from cogspec.sleep_v2 import SleepCompilerV2
from cogspec.tx_staging import apply_verified_tx

MCP_PROTOCOL_VERSION = "2026-07-28"
SERVER_INFO = {"name": "cog-mcp", "version": "1.0.0"}

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
_INJECTION_PATTERNS = (
    "ignore previous instructions",
    "ignore all previous",
    "system prompt",
    "</cog_data_fence>",
)

TOOL_SPECS: List[Dict[str, Any]] = [
    {
        "name": "cog.index_workspace",
        "description": "Incrementally index .h/.hpp/.cpp/.ini/.py/.uasset into 3-table GRAPH_CSR.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "root_path": {"type": "string"},
                "incremental": {"type": "boolean", "default": True},
                "scip_json_path": {"type": "string"},
            },
            "required": ["root_path"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "files_indexed": {"type": "integer"},
                "reindexed": {"type": "integer"},
                "skipped": {"type": "integer"},
                "defines": {"type": "integer"},
                "references": {"type": "integer"},
                "transforms": {"type": "integer"},
            },
            "required": ["files_indexed", "defines", "references", "transforms"],
        },
    },
    {
        "name": "cog.walk_chain",
        "description": "Walk upstream/downstream dependency chain in GRAPH_CSR (including .uasset & CoreRedirects).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol_or_path": {"type": "string"},
                "hop_limit": {"type": "integer", "default": 2},
                "direction": {"type": "string", "enum": ["upstream", "downstream", "both"], "default": "both"},
                "root_path": {"type": "string"},
            },
            "required": ["symbol_or_path"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "downstream_artifacts": {"type": "array", "items": {"type": "string"}},
                "upstream_artifacts": {"type": "array", "items": {"type": "string"}},
                "transforms": {"type": "array"},
                "dark_edges": {"type": "array"},
            },
            "required": ["query", "downstream_artifacts", "upstream_artifacts"],
        },
    },
    {
        "name": "cog.inspect_span",
        "description": "Inspect a file focus line with CogFrame192 registers, LOD-1 context, and +-16 verbatim window.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string"},
                "focus_line": {"type": "integer", "default": 1},
                "root_path": {"type": "string"},
            },
            "required": ["file_path"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string"},
                "cog_frame_192": {"type": "object"},
                "lod1_skeleton": {"type": "string"},
                "focus_line_text": {"type": "string"},
                "focus_window": {"type": "string"},
            },
            "required": ["file_path", "cog_frame_192"],
        },
    },
    {
        "name": "cog.apply_verified_tx",
        "description": "Stage multi-file edits off-disk, check Redirect closure + OracleGate, and commit atomically.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "root_path": {"type": "string"},
                "patches": {"type": "array", "items": {"type": "object"}},
                "verify_target": {"type": "string"},
                "prompt_args": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["patches"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "committed": {"type": "boolean"},
                "tx_generation_id": {"type": "integer"},
                "blast_radius_hop": {"type": "integer"},
                "affected_downstream": {"type": "array", "items": {"type": "string"}},
                "cog_frame_192": {"type": "object"},
                "oracle_backend": {"type": "string"},
                "reasons": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["committed", "blast_radius_hop", "cog_frame_192"],
        },
    },
    {
        "name": "cog.sleep_crystallize",
        "description": "Run 4-Gate Anti-Sludge Sleep v2 compilation from workspace verified traces.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace_path": {"type": "string"},
                "target_cartridge": {"type": "string"},
            },
            "required": ["workspace_path", "target_cartridge"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "rejected_sludge": {"type": "integer"},
                "held_nursery": {"type": "integer"},
                "promoted_invariants": {"type": "integer"},
                "promoted_templates": {"type": "integer"},
                "subsumed_count": {"type": "integer"},
                "bytes_before": {"type": "integer"},
                "bytes_after": {"type": "integer"},
            },
            "required": ["rejected_sludge", "promoted_invariants", "promoted_templates"],
        },
    },
    {
        "name": "cog.lookup",
        "description": "Batched lookup across .cgx/.cog cartridges, SQLite auto_index (C++/scripts/Markdown/BPs), and CogFrame192 line spans.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "root_path": {"type": "string", "default": "."},
                "query": {"type": "string"},
                "queries": {
                    "type": "array",
                    "items": {"oneOf": [{"type": "string"}, {"type": "object"}]},
                },
                "symbols": {"type": "array", "items": {"type": "string"}},
                "spans": {"type": "array", "items": {"type": "object"}},
                "cartridge_dirs": {"type": "array", "items": {"type": "string"}},
                "pvs_tags": {"type": "array", "items": {"type": "string"}},
                "include_index": {"type": "boolean", "default": True},
                "max_hits": {"type": "integer", "default": 6},
            },
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "hit_count": {"type": "integer"},
                "cartridge_hits": {"type": "array"},
                "index_hits": {"type": "array"},
                "spans": {"type": "array"},
                "fenced_context": {"type": "string"},
            },
            "required": ["hit_count", "cartridge_hits", "index_hits", "spans", "fenced_context"],
        },
    },
    {
        "name": "cog.explore",
        "description": "One-shot symbol/path explorer returning GRAPH_CSR call chain, CogFrame192 span, and fenced cartridge facts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol_or_path": {"type": "string"},
                "root_path": {"type": "string", "default": "."},
                "focus_line": {"type": "integer"},
                "hop_limit": {"type": "integer", "default": 2},
                "include_cartridges": {"type": "boolean", "default": True},
            },
            "required": ["symbol_or_path"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "resolved_file": {"type": ["string", "null"]},
                "focus_line": {"type": "integer"},
                "chain": {"type": "object"},
                "span": {"type": ["object", "null"]},
                "cartridge_hits": {"type": "array"},
                "memory_hits": {"type": "array"},
                "fenced_context": {"type": "string"},
            },
            "required": ["query", "chain", "fenced_context"],
        },
    },
    {
        "name": "cog.memory",
        "description": "Bounded L2 SessionMemoryArena (32 KiB-4 MiB) with U>T>A trust enforcement, LRU eviction, and CRC32 snapshots.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["put", "get", "delete", "list", "snapshot", "rollback", "status"],
                },
                "root_path": {"type": "string", "default": "."},
                "key": {"type": "string"},
                "value": {"type": "string"},
                "trust_ring": {"type": "string", "enum": ["U", "T", "A"], "default": "T"},
                "snap_id": {"type": "string"},
                "max_bytes": {"type": "integer"},
            },
            "required": ["action"],
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "ok": {"type": "boolean"},
            },
            "required": ["ok"],
        },
    },
    {
        "name": "cog.route",
        "description": "Inspect, switch, pin, or clear the active routed workspace for hooks and default MCP calls.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace": {"type": "string", "description": "Directory path or alias from routing_rules.json."},
                "pin": {"type": "boolean", "default": True},
                "clear": {"type": "boolean", "default": False},
                "conversation_id": {"type": "string"},
            },
        },
        "outputSchema": {
            "type": "object",
            "properties": {
                "ok": {"type": "boolean"},
            },
            "required": ["ok"],
        },
    },
]

_GRAPH_CACHE: Dict[str, DependencyGraphCSR] = {}


def is_injection_text(text: str) -> bool:
    low = text.lower()
    return any(pat in low for pat in _INJECTION_PATTERNS)


def _routing_rules_path() -> Path:
    raw = os.environ.get("COGSPEC_ROUTING_RULES", "").strip()
    return Path(raw) if raw else (Path.home() / ".cache" / "cogspec" / "routing_rules.json")


def _active_route_path() -> Path:
    raw = os.environ.get("COGSPEC_ACTIVE_ROUTE", "").strip()
    return Path(raw) if raw else (Path.home() / ".cache" / "cogspec" / "active_route.json")


def load_routing_rules() -> List[Dict[str, Any]]:
    rp = _routing_rules_path()
    if not rp.is_file():
        return []
    try:
        data = json.loads(rp.read_text(encoding="utf-8"))
        items = data.get("workspaces") if isinstance(data, dict) else None
        return [x for x in items if isinstance(x, dict) and x.get("path")] if isinstance(items, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def known_workspaces(extra: Optional[List[str]] = None) -> List[Path]:
    raw: List[str] = list(extra or [])
    env_known = os.environ.get("COGSPEC_KNOWN_WORKSPACES", "").strip()
    if env_known:
        raw.extend(tok.strip() for tok in re.split(r"[;|]", env_known) if tok.strip())
    for rule in load_routing_rules():
        raw.append(str(rule.get("path", "")).strip())
    out: List[Path] = []
    seen: set[Path] = set()
    for cand in raw:
        if not cand:
            continue
        p = Path(cand)
        if not (p.is_dir() and ((p / ".cog").is_dir() or (p / "cartridges").is_dir())):
            continue
        try:
            rp = p.resolve()
        except OSError:
            continue
        if rp not in seen:
            seen.add(rp)
            out.append(rp)
    return out


def extra_cartridge_dirs_for(roots: List[Path]) -> List[str]:
    norm_roots = {str(r.resolve()).replace("\\", "/").lower().rstrip("/") for r in roots if r.is_dir()}
    out: List[str] = []
    seen: set[str] = set()
    for rule in load_routing_rules():
        rpath = Path(str(rule["path"]))
        if not rpath.is_dir():
            continue
        rkey = str(rpath.resolve()).replace("\\", "/").lower().rstrip("/")
        if rkey not in norm_roots:
            continue
        for cdir in (rule.get("extra_cartridge_dirs") or []):
            cs = str(cdir).strip()
            if cs and cs not in seen and Path(cs).is_dir():
                seen.add(cs)
                out.append(cs)
    return out


def read_active_route() -> Dict[str, Any]:
    ap = _active_route_path()
    if not ap.is_file():
        return {}
    try:
        data = json.loads(ap.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def write_active_route(workspace: str, pinned: bool, source: str, conversation_id: str = "") -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "workspace": workspace,
        "pinned": bool(pinned),
        "source": source,
        "conversation_id": conversation_id,
    }
    ap = _active_route_path()
    try:
        ap.parent.mkdir(parents=True, exist_ok=True)
        ap.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass
    return data


def clear_active_route() -> None:
    ap = _active_route_path()
    try:
        if ap.is_file():
            ap.unlink()
    except OSError:
        pass


def resolve_workspace_alias(token: str, known: List[Path]) -> Optional[Path]:
    tok = token.strip()
    if not tok:
        return None
    cand = Path(tok)
    if cand.is_dir():
        try:
            return cand.resolve()
        except OSError:
            return cand
    low = tok.lower()
    for k in known:
        if k.name.lower() == low:
            return k
    for rule in load_routing_rules():
        aliases = [str(a).strip().lower() for a in (rule.get("aliases") or [])]
        if low in aliases:
            rp = Path(str(rule["path"]))
            if rp.is_dir():
                try:
                    return rp.resolve()
                except OSError:
                    return rp
    matches = [k for k in known if low in k.name.lower()]
    return matches[0] if len(matches) == 1 else None


def detect_workspace_from_path(path_str: str, known: List[Path]) -> Optional[Path]:
    if not path_str:
        return None
    norm = path_str.replace("\\", "/").lower().rstrip("/")
    best: Optional[Path] = None
    best_len = -1
    for k in known:
        kn = str(k).replace("\\", "/").lower().rstrip("/")
        if (norm == kn or norm.startswith(kn + "/")) and len(kn) > best_len:
            best = k
            best_len = len(kn)
    return best


def detect_workspace_from_command(cmd: str, known: List[Path]) -> Optional[Path]:
    if not cmd:
        return None
    norm = cmd.replace("\\", "/").lower()
    best: Optional[Path] = None
    best_len = -1
    for k in known:
        kn = str(k).replace("\\", "/").lower().rstrip("/")
        if kn in norm and len(kn) > best_len:
            best = k
            best_len = len(kn)
    if best is not None:
        return best
    for rule in load_routing_rules():
        rp = Path(str(rule["path"]))
        if not rp.is_dir():
            continue
        for pat in (rule.get("command_patterns") or []):
            try:
                if re.search(str(pat), cmd, re.IGNORECASE):
                    return rp.resolve()
            except re.error:
                continue
    return None


def detect_workspace_from_prompt(prompt: str, known: List[Path]) -> Optional[Path]:
    if not prompt:
        return None
    matched: List[Path] = []
    seen: set[Path] = set()
    rules = load_routing_rules()
    for rule in rules:
        rp = Path(str(rule["path"]))
        if not (rp.is_dir() and ((rp / ".cog").is_dir() or (rp / "cartridges").is_dir())):
            continue
        resolved = rp.resolve()
        for pat in (rule.get("prompt_patterns") or []):
            try:
                if re.search(str(pat), prompt, re.IGNORECASE):
                    if resolved not in seen:
                        seen.add(resolved)
                        matched.append(resolved)
                    break
            except re.error:
                continue
    if not rules:
        for k in known:
            if len(k.name) >= 4 and re.search(rf"\b{re.escape(k.name)}\b", prompt, re.IGNORECASE):
                if k not in seen:
                    seen.add(k)
                    matched.append(k)
    return matched[0] if len(matched) == 1 else None


def resolve_effective_root(raw_root: Any) -> Path:
    s = str(raw_root or "").strip()
    if s and s != ".":
        return Path(s)
    route = read_active_route()
    ws = str(route.get("workspace", "")).strip()
    if ws and Path(ws).is_dir():
        return Path(ws)
    return Path(".")


def fence_context(items: List[Dict[str, Any]]) -> str:
    """Wrap retrieved reference entries in a data-only fence."""
    if not items:
        return ""
    lines = ['<COG_DATA_FENCE trust="data-only">']
    for item in items:
        sym = str(item.get("symbol", "")).strip()
        val = str(item.get("typed_value", item.get("text", ""))).strip()
        val = re.sub(r"</?COG_DATA_FENCE[^>]*>", "", val, flags=re.IGNORECASE)
        ring = str(item.get("trust_ring", "")).strip()
        label = f"{ring}|{sym}" if ring else sym
        lines.append(f"- [{label}] {val}")
    lines.append("</COG_DATA_FENCE>")
    return "\n".join(lines)


def discover_cartridge_dirs(roots: List[Path], extra_dirs: Optional[List[str]] = None) -> List[Path]:
    """Discover .cgx/.cog cartridge directories under workspace roots plus optional explicit dirs."""
    candidates: List[Path] = []
    for raw in (extra_dirs or []):
        if raw:
            p = Path(raw)
            if p.is_dir():
                candidates.append(p)
    for root in roots:
        if not root.is_dir():
            continue
        for sub in ("cartridges", ".cog", "bundles"):
            sd = root / sub
            if not sd.is_dir():
                continue
            for child in sorted(sd.iterdir()):
                if (
                    child.is_dir()
                    and child.name.endswith((".cgx", ".cog"))
                    and (child / "knowledge" / "entries.jsonl").is_file()
                ):
                    candidates.append(child)
    dedup: List[Path] = []
    seen: set[Path] = set()
    for c in candidates:
        try:
            rc = c.resolve()
        except OSError:
            continue
        if rc not in seen and (rc / "knowledge" / "entries.jsonl").is_file():
            seen.add(rc)
            dedup.append(rc)
    return dedup


def load_cartridge_entries(cartridge_dirs: List[Path]) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    for cdir in cartridge_dirs:
        ep = cdir / "knowledge" / "entries.jsonl"
        if not ep.is_file():
            continue
        try:
            lines = ep.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for raw in lines:
            s = raw.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            typed_val = str(obj.get("typed_value", ""))
            if is_injection_text(typed_val) or is_injection_text(str(obj.get("symbol", ""))):
                continue
            obj.setdefault("entry_id", f"{cdir.stem}:{obj.get('symbol', 'entry')}")
            obj["_cartridge"] = cdir.name
            entries.append(obj)
    return entries


def search_cartridge_entries(
    entries: List[Dict[str, Any]],
    query_text: str,
    pvs_tags: Optional[List[str]] = None,
    max_hits: int = 6,
    strict_identifiers: bool = False,
) -> List[Dict[str, Any]]:
    """Score cartridge entries by exact symbol/alias match (strict mode) or token + PVS tag match."""
    q_tokens = [t.lower() for t in _TOKEN_RE.findall(query_text or "") if len(t) >= 2]
    if not q_tokens:
        return []
    tag_filter = {t.strip().lower() for t in (pvs_tags or []) if t and t.strip()}
    q_set = set(q_tokens)
    scored: List[Tuple[float, Dict[str, Any]]] = []

    for e in entries:
        etags = {str(t).strip().lower() for t in (e.get("pvs_tags") or []) if str(t).strip()}
        if tag_filter and etags and not (tag_filter & etags):
            continue
        sym_l = str(e.get("symbol", "")).strip().lower()
        sym_tail = sym_l.rsplit("/", 1)[-1].strip()
        aliases = {str(a).strip().lower() for a in (e.get("aliases") or []) if str(a).strip()}
        score = 0.0
        for tok in q_tokens:
            if tok == sym_l or (sym_tail and tok == sym_tail):
                score += 5.0
            elif tok in aliases:
                score += 3.0
        if not strict_identifiers:
            bag = set(_TOKEN_RE.findall(sym_l))
            for a in aliases:
                bag.update(_TOKEN_RE.findall(a))
            for t in etags:
                bag.update(_TOKEN_RE.findall(t))
            for tok in q_set:
                if tok in bag:
                    score += 1.0
        if score > 0:
            scored.append((score, e))

    scored.sort(key=lambda pair: (-pair[0], str(pair[1].get("entry_id", ""))))
    out: List[Dict[str, Any]] = []
    for _, e in scored[:max_hits]:
        out.append({k: v for k, v in e.items() if not k.startswith("_")})
    return out


def _get_graph(root: Path) -> DependencyGraphCSR:
    key = str(root.resolve())
    if key not in _GRAPH_CACHE:
        g = DependencyGraphCSR()
        g.index_workspace(root, incremental=False)
        auto_scip = root / ".cog" / "index.scip.json"
        if auto_scip.is_file():
            g.ingest_scip_json(auto_scip)
        _GRAPH_CACHE[key] = g
    return _GRAPH_CACHE[key]


def dispatch_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name == "cog.route":
        known = known_workspaces()
        if bool(args.get("clear", False)):
            clear_active_route()
            return {
                "ok": True,
                "action": "cleared",
                "routed_workspace": "",
                "pinned": False,
                "known_workspaces": [str(p) for p in known],
            }
        ws_tok = str(args.get("workspace", "")).strip()
        if not ws_tok:
            route = read_active_route()
            return {
                "ok": True,
                "action": "status",
                "routed_workspace": str(route.get("workspace", "")),
                "pinned": bool(route.get("pinned", False)),
                "source": str(route.get("source", "")),
                "known_workspaces": [str(p) for p in known],
            }
        resolved = resolve_workspace_alias(ws_tok, known)
        if resolved is None:
            return {
                "ok": False,
                "error": f"Unknown workspace or alias: {ws_tok}",
                "known_workspaces": [str(p) for p in known],
            }
        route = write_active_route(
            str(resolved),
            pinned=bool(args.get("pin", True)),
            source="mcp:cog.route",
            conversation_id=str(args.get("conversation_id", "")).strip(),
        )
        cart_dirs = discover_cartridge_dirs([resolved], extra_cartridge_dirs_for([resolved]))
        regs: Dict[str, Any] = {}
        reg_file = resolved / ".cog" / "registers.json"
        if reg_file.is_file():
            try:
                loaded = json.loads(reg_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    regs = loaded
            except (OSError, json.JSONDecodeError):
                pass
        return {
            "ok": True,
            "action": "routed",
            "routed_workspace": route["workspace"],
            "pinned": route["pinned"],
            "source": route["source"],
            "cartridges": [p.name for p in cart_dirs],
            "registers": regs,
        }

    if name == "cog.index_workspace":
        root = resolve_effective_root(args.get("root_path"))
        key = str(root.resolve())
        g = _GRAPH_CACHE.setdefault(key, DependencyGraphCSR())
        res = g.index_workspace(root, incremental=bool(args.get("incremental", True)))
        scip_arg = args.get("scip_json_path")
        scip_path = Path(str(scip_arg)) if scip_arg else (root / ".cog" / "index.scip.json")
        if scip_path.is_file():
            scip_stats = g.ingest_scip_json(scip_path)
            res["scip_defines_added"] = scip_stats["defines_added"]
            res["scip_references_added"] = scip_stats["references_added"]
        return res

    if name == "cog.walk_chain":
        root = resolve_effective_root(args.get("root_path"))
        g = _get_graph(root)
        return g.walk_chain(
            str(args["symbol_or_path"]),
            hop_limit=int(args.get("hop_limit", 2)),
            direction=str(args.get("direction", "both")),
        )

    if name == "cog.inspect_span":
        fpath = Path(args["file_path"])
        raw_root = str(args.get("root_path", "") or "").strip()
        root: Optional[Path] = resolve_effective_root(raw_root) if raw_root else (resolve_effective_root(".") if not fpath.is_absolute() else None)
        full = (root / fpath) if (root and not fpath.is_absolute()) else fpath
        if full.suffix.lower() == ".uasset":
            info = inspect_uasset_readonly(full)
            frame = CogFrame192(opaque_asset_refs=int(info["import_count"]))  # type: ignore[arg-type]
            return {
                "file_path": str(fpath),
                "cog_frame_192": frame.to_trace_dict(),
                "lod1_skeleton": "",
                "focus_line_text": f".uasset imports={info['import_count']}",
                "focus_window": json.dumps(info),
            }
        text = full.read_text(encoding="utf-8")
        focus_line = int(args.get("focus_line", 1))
        reg = scan_cpp_header_to_line(text, focus_line) if full.suffix.lower() in (".h", ".hpp", ".cpp") else None
        in_code, in_asset = 0, 0
        if root is not None:
            g = _get_graph(root)
            rel = full.relative_to(root).as_posix()
            for d in g.defines:
                if d["artifact_id"] == rel:
                    c, a = g.count_inbound_refs(d["symbol_id"])
                    in_code += c
                    in_asset += a
        frame = (
            CogFrame192.from_v1_register_file(reg, inbound_code_refs=in_code, opaque_asset_refs=in_asset)
            if reg is not None
            else CogFrame192(line_id=focus_line)
        )
        win, line_txt = _extract_focus_window(text, focus_line, radius=16)
        lod1 = _extract_lod1_skeleton(text, focus_line) if full.suffix.lower() in (".h", ".hpp") else ""
        return {
            "file_path": str(fpath),
            "cog_frame_192": frame.to_trace_dict(),
            "lod1_skeleton": lod1,
            "focus_line_text": line_txt,
            "focus_window": win,
        }

    if name == "cog.apply_verified_tx":
        root = Path(args.get("root_path", "."))
        g = _get_graph(root)
        patches = list(args["patches"])
        res = apply_verified_tx(
            workspace_root=root,
            patches=patches,
            graph=g,
            verify_target=args.get("verify_target"),
        )
        if res["committed"]:
            traces_file = root / ".cogspec_tx_traces.jsonl"
            trace_rec = {
                "file_id": patches[0].get("target_path", "unknown") if patches else "unknown",
                "code_before": "\n".join(str(p.get("bad_span", "")) for p in patches),
                "code_after": "\n".join(str(p.get("good_span", "")) for p in patches),
                "prompt_args": args.get("prompt_args", []),
                "has_core_redirect": any(str(p.get("target_path", "")).lower().endswith(".ini") for p in patches),
                "oracle_passed": True,
            }
            with open(traces_file, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(trace_rec) + "\n")
        return res

    if name == "cog.sleep_crystallize":
        ws = Path(args["workspace_path"])
        cart = Path(args["target_cartridge"])
        traces_file = ws / ".cogspec_tx_traces.jsonl"
        traces = (
            [json.loads(ln) for ln in traces_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
            if traces_file.exists()
            else []
        )
        compiler = SleepCompilerV2(cart)
        return compiler.compile_traces(traces)

    if name == "cog.lookup":
        root = resolve_effective_root(args.get("root_path"))
        query = str(args.get("query", "")).strip()
        queries_arg = args.get("queries") or []
        symbols_arg = [str(s).strip() for s in (args.get("symbols") or []) if str(s).strip()]
        spans_arg = args.get("spans") or []
        extra_carts = [str(c) for c in (args.get("cartridge_dirs") or []) if str(c).strip()]
        pvs_tags = [str(t) for t in (args.get("pvs_tags") or []) if str(t).strip()] or None
        include_index = bool(args.get("include_index", True))
        max_hits = max(1, min(20, int(args.get("max_hits", 6))))

        merged_extra = list(dict.fromkeys(extra_carts + (extra_cartridge_dirs_for([root]) if root.is_dir() else [])))
        cart_dirs = discover_cartridge_dirs([root] if root.is_dir() else [], merged_extra)
        entries = load_cartridge_entries(cart_dirs)

        query_specs: List[Tuple[str, Optional[List[str]], int]] = []
        if query:
            query_specs.append((query, pvs_tags, max_hits))
        if isinstance(queries_arg, list):
            for item in queries_arg:
                if isinstance(item, str) and item.strip():
                    query_specs.append((item.strip(), pvs_tags, max_hits))
                elif isinstance(item, dict) and str(item.get("query", "")).strip():
                    qt = [str(t) for t in (item.get("pvs_tags") or []) if str(t).strip()] or pvs_tags
                    qm = max(1, min(20, int(item.get("max_hits", max_hits))))
                    query_specs.append((str(item["query"]).strip(), qt, qm))

        cartridge_hits: List[Dict[str, Any]] = []
        seen_eids: set[str] = set()
        for q_text, q_tags, q_max in query_specs:
            for e in search_cartridge_entries(entries, q_text, pvs_tags=q_tags, max_hits=q_max):
                eid = str(e.get("entry_id", ""))
                if eid not in seen_eids:
                    seen_eids.add(eid)
                    cartridge_hits.append(e)
        if symbols_arg:
            for e in search_cartridge_entries(
                entries,
                " ".join(symbols_arg),
                pvs_tags=pvs_tags,
                max_hits=max(max_hits, len(symbols_arg)),
                strict_identifiers=True,
            ):
                eid = str(e.get("entry_id", ""))
                if eid not in seen_eids:
                    seen_eids.add(eid)
                    cartridge_hits.append(e)

        index_hits: List[Dict[str, Any]] = []
        seen_idx: set[Tuple[str, str, int]] = set()
        if include_index and root.is_dir():
            try:
                sync_workspace_index(root)
            except Exception:
                pass
            idx_queries: List[Tuple[str, Optional[List[str]], Optional[List[str]], int]] = []
            if symbols_arg:
                idx_queries.append(("", symbols_arg, pvs_tags, max(8, len(symbols_arg) * 2)))
            for q_text, q_tags, q_max in query_specs:
                idx_queries.append((q_text, None, q_tags, q_max))
            for q_text, q_syms, q_tags, q_max in idx_queries:
                try:
                    hits = query_index(root, query=q_text, symbols=q_syms, pvs_tags=q_tags, limit=q_max)
                except Exception:
                    hits = []
                for h in hits:
                    key = (h["symbol"], h["path"], int(h["line_no"]))
                    if key in seen_idx or is_injection_text(h["text"]) or is_injection_text(h["symbol"]):
                        continue
                    seen_idx.add(key)
                    index_hits.append(h)

        spans_out: List[Dict[str, Any]] = []
        if isinstance(spans_arg, list):
            for sp in spans_arg:
                if not isinstance(sp, dict):
                    continue
                fpath = Path(str(sp.get("file_path", "")))
                if not fpath.is_absolute() and root.is_dir():
                    fpath = root / fpath
                line_no = max(1, int(sp.get("focus_line", sp.get("line_no", 1))))
                if not fpath.is_file():
                    spans_out.append({"ok": False, "file_path": str(fpath), "focus_line": line_no, "error": "File not found"})
                    continue
                text = fpath.read_text(encoding="utf-8", errors="replace")
                if fpath.suffix.lower() in {".h", ".hpp", ".cpp", ".c"}:
                    reg = scan_cpp_header_to_line(text, line_no)
                    frame = CogFrame192.from_v1_register_file(reg)
                else:
                    frame = CogFrame192(line_id=line_no)
                spans_out.append({
                    "ok": True,
                    "file_path": str(fpath),
                    "focus_line": line_no,
                    "cog_frame_192": frame.to_trace_dict(),
                })

        fenced_items: List[Dict[str, Any]] = [{**e, "trust_ring": "U"} for e in cartridge_hits]
        for h in index_hits:
            fenced_items.append({"symbol": f"{h['symbol']} [{h['kind']}]", "typed_value": h["text"], "trust_ring": "T"})
        fenced = fence_context(fenced_items)
        return {
            "hit_count": len(cartridge_hits) + len(index_hits),
            "cartridge_hits": cartridge_hits,
            "index_hits": index_hits,
            "spans": spans_out,
            "fenced_context": fenced,
        }

    if name == "cog.explore":
        root = resolve_effective_root(args.get("root_path"))
        query = str(args["symbol_or_path"]).strip()
        g = _get_graph(root)
        chain = g.walk_chain(query, hop_limit=int(args.get("hop_limit", 2)), direction="both")

        resolved_file: Optional[str] = None
        if (root / query).is_file():
            resolved_file = Path(query).as_posix()
        else:
            q_name = Path(query).name
            for d in g.defines:
                if d.get("qualified_id") == query:
                    resolved_file = str(d["artifact_id"])
                    break
            if resolved_file is None:
                for d in g.defines:
                    if d["symbol_id"] == query or Path(d["artifact_id"]).name == q_name:
                        resolved_file = str(d["artifact_id"])
                        break

        explicit_line = args.get("focus_line")
        focus_line = int(explicit_line) if explicit_line is not None else 1
        if explicit_line is None and resolved_file and not resolved_file.lower().endswith(".uasset"):
            candidate = root / resolved_file
            if candidate.is_file():
                leaf = query.rsplit("::", 1)[-1]
                for idx, ln in enumerate(candidate.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
                    if query in ln or (leaf and leaf in ln):
                        focus_line = idx
                        break

        span: Optional[Dict[str, Any]] = None
        if resolved_file and (root / resolved_file).is_file():
            span = dispatch_tool(
                "cog.inspect_span",
                {"file_path": resolved_file, "focus_line": focus_line, "root_path": str(root)},
            )

        cartridge_hits: List[Dict[str, Any]] = []
        fenced_items: List[Dict[str, Any]] = []
        if bool(args.get("include_cartridges", True)):
            lk = dispatch_tool(
                "cog.lookup",
                {
                    "root_path": str(root),
                    "symbols": list(chain.get("symbols") or [query]),
                    "include_index": False,
                    "max_hits": 4,
                },
            )
            cartridge_hits = lk["cartridge_hits"]
            fenced_items.extend({**e, "trust_ring": "U"} for e in cartridge_hits)

        memory_hits: List[Dict[str, Any]] = []
        arena_path = root / ".cog" / "session_arena.json"
        if arena_path.is_file():
            arena = SessionMemoryArena.load(arena_path)
            terms = [query] + [str(s) for s in (chain.get("symbols") or [])]
            memory_hits = arena.query(terms, max_hits=4)
            for m in memory_hits:
                fenced_items.append(
                    {"symbol": f"mem:{m['key']}", "typed_value": m["value"], "trust_ring": m["trust_ring"]}
                )

        return {
            "query": query,
            "resolved_file": resolved_file,
            "focus_line": focus_line,
            "chain": chain,
            "span": span,
            "cartridge_hits": cartridge_hits,
            "memory_hits": memory_hits,
            "fenced_context": fence_context(fenced_items),
        }

    if name == "cog.memory":
        root = resolve_effective_root(args.get("root_path"))
        action = str(args["action"]).strip().lower()
        arena_path = root / ".cog" / "session_arena.json"
        max_b = int(args.get("max_bytes", ARENA_DEFAULT_BYTES) or ARENA_DEFAULT_BYTES)
        arena = SessionMemoryArena.load(arena_path, max_bytes=max_b)
        tier = _RING_TO_TIER.get(str(args.get("trust_ring", "T")).upper(), TRUST_TOOL)

        if action == "put":
            out = arena.put(str(args["key"]), str(args["value"]), trust_tier=tier)
            arena.save(arena_path)
            return out
        if action == "get":
            ent = arena.get(str(args["key"]))
            return {"ok": ent is not None, "entry": ent}
        if action == "delete":
            deleted = arena.delete(str(args["key"]), caller_tier=tier)
            if deleted:
                arena.save(arena_path)
            return {"ok": deleted, "key": str(args["key"])}
        if action == "list":
            return {"ok": True, "entries": arena.list_entries(), **arena.status()}
        if action == "snapshot":
            sid = arena.snapshot(args.get("snap_id"))
            arena.save(arena_path)
            return {"ok": True, "snap_id": sid, **arena.status()}
        if action == "rollback":
            out = arena.rollback(args.get("snap_id"))
            arena.save(arena_path)
            return out
        if action == "status":
            return {"ok": True, **arena.status()}
        raise ValueError(f"Unknown cog.memory action: {action}")

    raise KeyError(f"Unknown MCP tool: {name}")


def handle_jsonrpc(req: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    req_id = req.get("id")
    method = req.get("method", "")
    params = req.get("params") or {}

    if method == "notifications/initialized" or req_id is None:
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
            },
        }

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": TOOL_SPECS},
        }

    if method == "tools/call":
        tname = str(params.get("name", ""))
        targs = dict(params.get("arguments") or {})
        try:
            structured = dispatch_tool(tname, targs)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(structured)}],
                    "structuredContent": structured,
                    "isError": False,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def main() -> int:
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        req = json.loads(raw)
        resp = handle_jsonrpc(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
