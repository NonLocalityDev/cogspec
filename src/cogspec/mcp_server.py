"""Stateless-request JSON-RPC 2.0 stdio MCP server (cog-mcp/1.0, MCP-Protocol-Version: 2026-07-28)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

os.environ.setdefault("CUDA_VISIBLE_DEVICES", "")

from cogspec.cog_frame import CogFrame192
from cogspec.graph_csr import DependencyGraphCSR, inspect_uasset_readonly
from cogspec.loadout_runner import _extract_focus_window, _extract_lod1_skeleton
from cogspec.register_file import scan_cpp_header_to_line
from cogspec.sleep_v2 import SleepCompilerV2
from cogspec.tx_staging import apply_verified_tx

MCP_PROTOCOL_VERSION = "2026-07-28"
SERVER_INFO = {"name": "cog-mcp", "version": "1.0.0"}

TOOL_SPECS: List[Dict[str, Any]] = [
    {
        "name": "cog.index_workspace",
        "description": "Incrementally index .h/.hpp/.cpp/.ini/.py/.uasset into 3-table GRAPH_CSR.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "root_path": {"type": "string"},
                "incremental": {"type": "boolean", "default": True},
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
]

_GRAPH_CACHE: Dict[str, DependencyGraphCSR] = {}


def _get_graph(root: Path) -> DependencyGraphCSR:
    key = str(root.resolve())
    if key not in _GRAPH_CACHE:
        g = DependencyGraphCSR()
        g.index_workspace(root, incremental=False)
        _GRAPH_CACHE[key] = g
    return _GRAPH_CACHE[key]


def dispatch_tool(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name == "cog.index_workspace":
        root = Path(args["root_path"])
        key = str(root.resolve())
        g = _GRAPH_CACHE.setdefault(key, DependencyGraphCSR())
        return g.index_workspace(root, incremental=bool(args.get("incremental", True)))

    if name == "cog.walk_chain":
        root = Path(args.get("root_path", "."))
        g = _get_graph(root)
        return g.walk_chain(
            str(args["symbol_or_path"]),
            hop_limit=int(args.get("hop_limit", 2)),
            direction=str(args.get("direction", "both")),
        )

    if name == "cog.inspect_span":
        fpath = Path(args["file_path"])
        root = Path(args["root_path"]) if args.get("root_path") else None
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
