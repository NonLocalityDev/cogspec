"""Portable zero-dependency Antigravity (AGY) lifecycle hooks for CogSpec v2.1.

Usage:
    python -m cogspec.agy_hooks --hook PreInvocation|PreToolUse|PostToolUse|Stop
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

from cogspec.auto_index import index_single_file, index_stats, sync_workspace_index
from cogspec.cog_frame import SessionMemoryArena, TRUST_USER
from cogspec.mcp_server import (
    detect_workspace_from_command,
    detect_workspace_from_path,
    detect_workspace_from_prompt,
    discover_cartridge_dirs,
    extra_cartridge_dirs_for,
    fence_context,
    known_workspaces,
    load_cartridge_entries,
    read_active_route,
    search_cartridge_entries,
    write_active_route,
)

INJECTED_ENTRY_TTL_TURNS = 8

_DEFAULT_VERIFY_CMD_RE = (
    r"pytest|unittest|cargo\s+test|go\s+test|npm\s+test|cmake\s+--build|msbuild|"
    r"Build\.bat|build_.*\.ps1|UnrealEditor(?:-Cmd)?\.exe|verify_v2_end_to_end"
)

_SOURCE_SUFFIXES = {
    ".h",
    ".hpp",
    ".cpp",
    ".c",
    ".py",
    ".rs",
    ".go",
    ".ts",
    ".gd",
    ".luau",
    ".slang",
}


def _verify_cmd_re() -> re.Pattern[str]:
    pat = os.environ.get("COGSPEC_VERIFY_CMD_REGEX", "").strip() or _DEFAULT_VERIFY_CMD_RE
    return re.compile(pat, re.IGNORECASE)


def _normalize_path(p: str) -> str:
    return p.replace("\\", "/")


def _is_scratch_dir(path_str: str) -> bool:
    norm = _normalize_path(path_str).lower().rstrip("/")
    return "/.gemini/antigravity/brain/" in norm or norm.endswith("/.gemini/antigravity/brain")


def _active_workspaces(workspace_paths: List[str], cwd: str = "") -> List[Path]:
    raw: List[str] = [w for w in workspace_paths if w]
    if (not raw) and cwd and (not _is_scratch_dir(cwd)):
        raw.append(cwd)
    roots: List[Path] = []
    seen: set[Path] = set()
    for cand in raw:
        p = Path(cand)
        if not p.is_dir():
            continue
        try:
            rp = p.resolve()
        except OSError:
            continue
        if rp not in seen:
            seen.add(rp)
            roots.append(rp)
    return roots


def _state_path_for(payload: Dict[str, Any]) -> Path:
    art_dir = str(payload.get("artifactDirectoryPath", "")).strip()
    cid = re.sub(r"[^A-Za-z0-9_-]+", "_", str(payload.get("conversationId", "default")).strip()) or "default"
    if art_dir:
        return Path(art_dir) / "scratch" / ".cog_state.json"
    return Path.home() / ".cache" / "cogspec" / "state" / f"{cid}.json"


def _load_state(state_path: Path, cid: str) -> Dict[str, Any]:
    default: Dict[str, Any] = {
        "conversation_id": cid,
        "turn_index": 0,
        "injected_entry_turns": {},
        "registers_injected": False,
        "registers_sha256": "",
        "registers_turn": 0,
        "catalog_injected": False,
        "catalog_sha256": "",
        "catalog_turn": 0,
        "arena_injected": False,
        "arena_sha256": "",
        "arena_turn": 0,
        "dirty_files": [],
        "routed_workspace": "",
        "route_pinned": False,
        "route_source": "",
    }
    if not state_path.is_file():
        return default
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("conversation_id") != cid:
            return default
        for k, v in default.items():
            data.setdefault(k, v)
        return data
    except (OSError, json.JSONDecodeError):
        return default


def _save_state(state_path: Path, state: Dict[str, Any]) -> None:
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass


def _read_workspace_registers(roots: List[Path]) -> List[Tuple[Dict[str, Any], Path]]:
    out: List[Tuple[Dict[str, Any], Path]] = []
    for root in roots:
        cand = root / ".cog" / "registers.json"
        if not cand.is_file():
            continue
        try:
            data = json.loads(cand.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            out.append((data, root))
    return out


def _check_declarative_oracle(tool_name: str, args: Dict[str, Any], roots: List[Path]) -> Tuple[str, str]:
    tname = tool_name.lower().removeprefix("cortex_step_type_")
    if tname not in ("write_file", "edit_file"):
        return ("allow", "")
    raw_path = _normalize_path(str(args.get("Path", "")))
    if tname == "write_file":
        text = str(args.get("Content", ""))
    else:
        parts: List[str] = []
        if args.get("Replacement") is not None:
            parts.append(str(args.get("Replacement", "")))
        for item in (args.get("Edits") or []):
            if isinstance(item, dict) and item.get("Replacement") is not None:
                parts.append(str(item.get("Replacement", "")))
        text = "\n".join(parts)

    for root in roots:
        rules_file = root / ".cog" / "oracle_rules.json"
        if not rules_file.is_file():
            continue
        try:
            rules = json.loads(rules_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(rules, list):
            continue
        for rule in rules:
            if not isinstance(rule, dict):
                continue
            pat = str(rule.get("pattern", "")).strip()
            path_pat = str(rule.get("path_pattern", "")).strip()
            if not pat:
                continue
            if path_pat and not re.search(path_pat, raw_path, re.IGNORECASE):
                continue
            if re.search(pat, text):
                msg = str(rule.get("message", f"Blocked pattern '{pat}' in {raw_path}"))
                return ("deny", f"[CogSpec OracleGate] {msg}")
    return ("allow", "")


def _build_catalog_text(cartridge_dirs: List[Path], roots: List[Path]) -> str:
    lines: List[str] = ["[CogSpec Catalog] Call cog.lookup(queries/symbols/spans) for batched fetch:"]
    for cdir in cartridge_dirs:
        ep = cdir / "knowledge" / "entries.jsonl"
        if not ep.is_file():
            continue
        count = 0
        tag_counts: Dict[str, int] = {}
        try:
            for raw in ep.read_text(encoding="utf-8", errors="replace").splitlines():
                s = raw.strip()
                if not s:
                    continue
                count += 1
                try:
                    obj = json.loads(s)
                except json.JSONDecodeError:
                    continue
                for tag in obj.get("pvs_tags") or []:
                    t = str(tag).strip().lower()
                    if t:
                        tag_counts[t] = tag_counts.get(t, 0) + 1
        except OSError:
            continue
        if count == 0:
            continue
        top_tags = [t for t, _ in sorted(tag_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:10]]
        extra = len(tag_counts) - len(top_tags)
        tag_str = ", ".join(top_tags) + (f" (+{extra} more)" if extra > 0 else "")
        lines.append(f"- {cdir.stem} ({count} entries | pvs: {tag_str})")

    for root in roots:
        try:
            stats = index_stats(root)
        except Exception:
            stats = {}
        if stats:
            parts = [f"{k}={v}" for k, v in sorted(stats.items()) if v > 0]
            if parts:
                lines.append(f"- auto_index ({root.name}): " + ", ".join(parts))
    return "\n".join(lines) if len(lines) > 1 else ""


def _guard_enabled(root: Path) -> bool:
    if os.environ.get("COGSPEC_FORGETTING_GUARD", "").strip() == "1":
        return True
    return (root / ".cog").is_dir() or (root / "cartridges").is_dir()


def _read_workspace_arena_u_entries(roots: List[Path]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for root in roots:
        arena_path = root / ".cog" / "session_arena.json"
        if not arena_path.is_file():
            continue
        try:
            arena = SessionMemoryArena.load(arena_path)
        except Exception:
            continue
        u_rows = [e for e in arena.list_entries() if int(e["trust_tier"]) == TRUST_USER][:6]
        for e in u_rows:
            items.append({"symbol": f"mem:{e['key']}", "typed_value": e["value"], "trust_ring": "U"})
    return items


def _checkpoint_workspace_arenas(roots: List[Path]) -> None:
    for root in roots:
        arena_path = root / ".cog" / "session_arena.json"
        if not arena_path.is_file():
            continue
        try:
            arena = SessionMemoryArena.load(arena_path)
            if not arena.entries:
                continue
            if arena.snapshots:
                last_snap = list(arena.snapshots.values())[-1]
                if int(last_snap.get("tx_generation_id", -1)) == arena.tx_generation_id:
                    continue
            arena.snapshot()
            arena.save(arena_path)
        except Exception:
            continue


def _clear_dirty_for_command(state: Dict[str, Any], cmd: str) -> bool:
    if state.get("dirty_files") and _verify_cmd_re().search(cmd):
        state["dirty_files"] = []
        return True
    return False


def _apply_route_to_state(
    state: Dict[str, Any],
    target: Path,
    source: str,
    pinned: bool = False,
    cid: str = "",
) -> bool:
    try:
        resolved = str(target.resolve())
    except OSError:
        resolved = str(target)
    if state.get("routed_workspace") == resolved and bool(state.get("route_pinned", False)) == bool(pinned):
        return False
    state["routed_workspace"] = resolved
    state["route_pinned"] = bool(pinned)
    state["route_source"] = source
    state["registers_injected"] = False
    state["catalog_injected"] = False
    state["arena_injected"] = False
    write_active_route(resolved, pinned=bool(pinned), source=source, conversation_id=cid if pinned else "")
    return True


def _effective_roots(roots: List[Path], state: Dict[str, Any]) -> List[Path]:
    routed = str(state.get("routed_workspace", "")).strip()
    if routed and Path(routed).is_dir():
        try:
            return [Path(routed).resolve()]
        except OSError:
            return [Path(routed)]
    return list(roots)


def handle_hook(event_name: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    cid = str(payload.get("conversationId", "default")).strip() or "default"
    ws_paths = [str(x) for x in (payload.get("workspacePaths") or [])]
    cwd = str(payload.get("cwd", ""))
    roots = _active_workspaces(ws_paths, cwd)
    state_path = _state_path_for(payload)

    if event_name == "PreInvocation":
        if int(payload.get("invocationNum", 0)) != 0 or not roots:
            return {}
        state = _load_state(state_path, cid)
        turn_idx = int(state.get("turn_index", 0)) + 1
        state["turn_index"] = turn_idx
        user_input = str(payload.get("lastUserInput", "")).strip()
        known = known_workspaces([str(r) for r in roots])

        active_route = read_active_route()
        route_ws = str(active_route.get("workspace", "")).strip()
        route_cid = str(active_route.get("conversation_id", "")).strip()
        if active_route.get("pinned") and route_ws and Path(route_ws).is_dir() and (not route_cid or route_cid == cid):
            resolved_r = str(Path(route_ws).resolve())
            if state.get("routed_workspace") != resolved_r or not state.get("route_pinned"):
                state["routed_workspace"] = resolved_r
                state["route_pinned"] = True
                state["route_source"] = str(active_route.get("source", "mcp:cog.route"))
                state["registers_injected"] = False
                state["catalog_injected"] = False
                state["arena_injected"] = False
        elif state.get("route_pinned") and not route_ws:
            state["routed_workspace"] = ""
            state["route_pinned"] = False
            state["route_source"] = ""
            state["registers_injected"] = False
            state["catalog_injected"] = False
            state["arena_injected"] = False

        if (not state.get("route_pinned")) and user_input:
            detected = detect_workspace_from_prompt(user_input, known)
            if detected is not None:
                _apply_route_to_state(state, detected, "prompt", pinned=False, cid=cid)

        eff_roots = _effective_roots(roots, state)
        for root in eff_roots:
            try:
                sync_workspace_index(root)
            except Exception:
                pass

        cart_dirs = discover_cartridge_dirs(eff_roots, extra_cartridge_dirs_for(eff_roots))
        chunks: List[str] = []

        reg_stale = False
        cat_stale = False
        reg_entries = _read_workspace_registers(eff_roots)
        if reg_entries:
            reg_sha = hashlib.sha256(
                json.dumps([(str(r), d) for d, r in reg_entries], sort_keys=True).encode("utf-8")
            ).hexdigest()[:16]
            reg_stale = (
                (not state.get("registers_injected"))
                or (state.get("registers_sha256") != reg_sha)
                or ((turn_idx - int(state.get("registers_turn", 0))) >= INJECTED_ENTRY_TTL_TURNS)
            )
            if reg_stale:
                multi = len(reg_entries) > 1
                for regs, root in reg_entries:
                    label = f"CogSpec RegisterFile:{root.name}" if multi else "CogSpec RegisterFile"
                    summary = " | ".join(f"{k}={v}" for k, v in regs.items() if isinstance(v, (str, int, float, bool)))
                    if summary:
                        chunks.append(f"[{label}] {summary}")
                state["registers_injected"] = True
                state["registers_sha256"] = reg_sha
                state["registers_turn"] = turn_idx

        catalog_text = _build_catalog_text(cart_dirs, eff_roots)
        if catalog_text:
            cat_sha = hashlib.sha256(catalog_text.encode("utf-8")).hexdigest()[:16]
            cat_stale = (
                (not state.get("catalog_injected"))
                or (state.get("catalog_sha256") != cat_sha)
                or ((turn_idx - int(state.get("catalog_turn", 0))) >= INJECTED_ENTRY_TTL_TURNS)
            )
            if cat_stale:
                chunks.append(catalog_text)
                state["catalog_injected"] = True
                state["catalog_sha256"] = cat_sha
                state["catalog_turn"] = turn_idx

        routed_ws = str(state.get("routed_workspace", "")).strip()
        if routed_ws and eff_roots != roots and (reg_stale or cat_stale):
            chunks.insert(
                0,
                f"[CogSpec Route] active={Path(routed_ws).name} "
                f"(source={state.get('route_source', 'auto')}, pinned={bool(state.get('route_pinned', False))})",
            )

        arena_items = _read_workspace_arena_u_entries(eff_roots)
        if arena_items:
            arena_sha = hashlib.sha256(json.dumps(arena_items, sort_keys=True).encode("utf-8")).hexdigest()[:16]
            arena_stale = (
                (not state.get("arena_injected"))
                or (state.get("arena_sha256") != arena_sha)
                or ((turn_idx - int(state.get("arena_turn", 0))) >= INJECTED_ENTRY_TTL_TURNS)
            )
            if arena_stale:
                chunks.append(fence_context(arena_items))
                state["arena_injected"] = True
                state["arena_sha256"] = arena_sha
                state["arena_turn"] = turn_idx

        entry_turns: Dict[str, int] = {
            str(k): int(v) for k, v in dict(state.get("injected_entry_turns") or {}).items()
            if (turn_idx - int(v)) < INJECTED_ENTRY_TTL_TURNS
        }
        user_input = str(payload.get("lastUserInput", "")).strip()
        if user_input and cart_dirs:
            entries = load_cartridge_entries(cart_dirs)
            hits = search_cartridge_entries(entries, user_input, max_hits=6, strict_identifiers=True)
            new_hits = [e for e in hits if str(e.get("entry_id", "")) not in entry_turns]
            if new_hits:
                chunks.append(fence_context(new_hits))
                for e in new_hits:
                    entry_turns[str(e.get("entry_id", ""))] = turn_idx
        state["injected_entry_turns"] = entry_turns

        _save_state(state_path, state)
        if chunks:
            return {
                "injectSteps": [{"systemMessage": {"systemMessage": "\n".join(chunks)}}],
                "terminationBehavior": "",
            }
        return {}

    if event_name == "PreToolUse":
        state = _load_state(state_path, cid)
        eff_roots = _effective_roots(roots, state)
        tc = payload.get("toolCall") or {}
        tname = str(tc.get("name", ""))
        targs = tc.get("args") or {}
        targs_dict = targs if isinstance(targs, dict) else {}
        decision, reason = _check_declarative_oracle(tname, targs_dict, eff_roots)
        if decision != "allow":
            return {"decision": decision, "reason": reason}
        # Clear dirty flags on launch so async/background verify runs do not false-trigger Stop.
        if tname.lower().removeprefix("cortex_step_type_") == "run_command":
            if _clear_dirty_for_command(state, str(targs_dict.get("CommandLine", ""))):
                _checkpoint_workspace_arenas(eff_roots)
                _save_state(state_path, state)
        return {"decision": "allow"}

    if event_name == "PostToolUse":
        if payload.get("error"):
            return {}
        state = _load_state(state_path, cid)
        tc = payload.get("toolCall") or {}
        tname = str(tc.get("name", "")).lower().removeprefix("cortex_step_type_")
        targs = tc.get("args") or {}
        if not isinstance(targs, dict):
            return {}
        changed = False
        known = known_workspaces([str(r) for r in roots])
        if not state.get("route_pinned"):
            detected_ws: Path | None = None
            if tname in ("read_file", "write_file", "edit_file"):
                detected_ws = detect_workspace_from_path(str(targs.get("Path", "")), known)
            elif tname == "run_command":
                detected_ws = detect_workspace_from_command(str(targs.get("CommandLine", "")), known)
            if detected_ws is not None and _apply_route_to_state(state, detected_ws, f"tool:{tname}", pinned=False, cid=cid):
                changed = True
        eff_roots = _effective_roots(roots, state)
        if tname in ("write_file", "edit_file"):
            raw_p = _normalize_path(str(targs.get("Path", "")))
            if raw_p:
                fpath = Path(raw_p)
                for root in eff_roots:
                    try:
                        fpath.resolve().relative_to(root.resolve())
                    except (OSError, ValueError):
                        continue
                    try:
                        index_single_file(root, fpath)
                    except Exception:
                        pass
                    if _guard_enabled(root) and fpath.suffix.lower() in _SOURCE_SUFFIXES:
                        dirty = list(state.get("dirty_files") or [])
                        if raw_p not in dirty:
                            dirty.append(raw_p)
                            state["dirty_files"] = dirty
                            changed = True
                    break
        elif tname == "run_command":
            if _clear_dirty_for_command(state, str(targs.get("CommandLine", ""))):
                _checkpoint_workspace_arenas(eff_roots)
                changed = True
        if changed:
            _save_state(state_path, state)
        return {}

    if event_name == "Stop":
        state = _load_state(state_path, cid)
        dirty = list(state.get("dirty_files") or [])
        cont = bool(payload.get("continuationActive", False))
        term = str(payload.get("terminationReason", ""))
        if dirty and (not cont) and term == "NO_TOOL_CALL":
            state["dirty_files"] = []
            _save_state(state_path, state)
            names = ", ".join(Path(x).name for x in dirty[:4])
            return {
                "decision": "continue",
                "reason": (
                    f"[CogSpec ForgettingGuard] Modified source files ({names}) "
                    "without running build/test verification. Verify before finishing."
                ),
            }
        return {"decision": "stop"}

    return {}


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cogspec.agy_hooks", description="CogSpec Portable AGY Lifecycle Hooks")
    parser.add_argument("--hook", required=True, choices=["PreInvocation", "PreToolUse", "PostToolUse", "Stop"])
    args = parser.parse_args(argv)

    raw = sys.stdin.read().strip()
    payload = json.loads(raw) if raw else {}
    out = handle_hook(args.hook, payload if isinstance(payload, dict) else {})
    sys.stdout.write(json.dumps(out) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
