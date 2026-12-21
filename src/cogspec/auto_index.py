"""Pure-stdlib SQLite local auto-index for C++/C headers, scripts, Markdown specs, and Blueprint metadata."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_MAX_FILE_BYTES = 1_000_000

_SKIP_DIRS = {
    "__pycache__",
    "node_modules",
    "build",
    "dist",
    "target",
    "intermediate",
    "saved",
    "binaries",
    "deriveddatacache",
    "thirdparty",
    "venv",
}

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    mtime REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS symbols (
    symbol TEXT NOT NULL,
    symbol_lower TEXT NOT NULL,
    kind TEXT NOT NULL,
    path TEXT NOT NULL,
    line_no INTEGER NOT NULL,
    tags TEXT NOT NULL,
    summary TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (symbol, path, line_no)
);
CREATE INDEX IF NOT EXISTS idx_symbols_lower ON symbols(symbol_lower);
CREATE INDEX IF NOT EXISTS idx_symbols_path ON symbols(path);
CREATE INDEX IF NOT EXISTS idx_symbols_kind ON symbols(kind);
"""

_SKIP_METHODS = {
    "if",
    "for",
    "while",
    "switch",
    "return",
    "sizeof",
    "alignof",
    "decltype",
    "GENERATED_BODY",
    "GENERATED_UCLASS_BODY",
    "GENERATED_USTRUCT_BODY",
    "UPROPERTY",
    "UFUNCTION",
    "UCLASS",
    "USTRUCT",
    "UENUM",
    "UINTERFACE",
    "DECLARE_DYNAMIC_MULTICAST_DELEGATE",
}

_CPP_TYPE_RE = re.compile(
    r"^\s*(?:template\s*<[^>]*>\s*)?(class|struct|enum\s+class|enum)\s+"
    r"(?:[A-Z0-9_]+_API\s+)?([A-Za-z_][A-Za-z0-9_]*)"
    r"(?:\s*:\s*(?:public|protected|private)?\s*([A-Za-z_][A-Za-z0-9_:<>]*))?"
)
_CPP_METHOD_RE = re.compile(
    r"^\s*(?:virtual\s+|static\s+|FORCEINLINE\s+|inline\s+|constexpr\s+|explicit\s+|friend\s+)*"
    r"(?:[A-Za-z_][A-Za-z0-9_:<>*,&\s]*?)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\([^;]*\)\s*(?:const)?\s*(?:override|final|noexcept|;\s*$|\{|$)"
)
_GD_CLASS_RE = re.compile(r"^\s*(?:class_name|extends)\s+([A-Za-z_][A-Za-z0-9_.]*)")
_PY_CLASS_RE = re.compile(r"^\s*class\s+([A-Za-z_][A-Za-z0-9_]*)(?:\s*\(([^)]*)\))?\s*:")
_PY_DEF_RE = re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_SCRIPT_FUNC_RE = re.compile(r"^\s*(?:static\s+)?(?:func|function|void|float4|float3|float|bool|int)\s+([A-Za-z_][A-Za-z0-9_.:]*)\s*\(")
_MD_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
_PATH_REF_RE = re.compile(r"(?:src|Source|Content|Config|docs|Docs|modules|addons|scripts|shaders)/[A-Za-z0-9_./-]+\.[A-Za-z0-9]+")


def _index_dir() -> Path:
    override = os.environ.get("COGSPEC_INDEX_DIR", "").strip()
    if override:
        return Path(override)
    return Path.home() / ".cache" / "cogspec" / "index"


def _norm_rel(path: Path, root: Path) -> str:
    try:
        return os.path.relpath(path, root).replace("\\", "/")
    except ValueError:
        return path.as_posix()


def _tags_from_rel(rel_path: str, kind: str) -> str:
    parts = [p.lower() for p in Path(rel_path).with_suffix("").parts]
    tags = {kind.lower()}
    for p in parts:
        if p in {"src", "source", "public", "private", "docs", "modules", "scripts", "shaders", "content"}:
            continue
        for tok in _TOKEN_RE.findall(p):
            if len(tok) >= 2:
                tags.add(tok.lower())
    return ",".join(sorted(tags)[:16])


def index_db_path(workspace_root: Path) -> Path:
    resolved = str(workspace_root.resolve()).lower()
    digest = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:8]
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", workspace_root.name).strip("_") or "workspace"
    return _index_dir() / f"{slug}_{digest}.sqlite"


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=2000")
    conn.executescript(_SCHEMA_SQL)
    return conn


def _configured_doc_dirs(workspace_root: Path) -> List[Path]:
    dirs: List[Path] = []
    reg_file = workspace_root / ".cog" / "registers.json"
    if reg_file.is_file():
        try:
            regs = json.loads(reg_file.read_text(encoding="utf-8"))
            for key in ("docs_dir", "sanitized_docs_dir"):
                raw = str(regs.get(key, "")).strip() if isinstance(regs, dict) else ""
                if raw:
                    cand = Path(raw)
                    dirs.append(cand if cand.is_absolute() else workspace_root / cand)
        except (OSError, json.JSONDecodeError):
            pass
    for name in ("docs", "Docs"):
        cand = workspace_root / name
        if cand.is_dir():
            dirs.append(cand)
    return dirs


def _is_under_any(path: Path, roots: List[Path]) -> bool:
    try:
        rp = path.resolve()
    except OSError:
        return False
    for r in roots:
        try:
            rp.relative_to(r.resolve())
            return True
        except (OSError, ValueError):
            continue
    return False


def _is_within_size_limit(path: Path) -> bool:
    try:
        return path.stat().st_size <= _MAX_FILE_BYTES
    except OSError:
        return False


def _classify_kind(fp: Path, doc_roots: List[Path]) -> Optional[str]:
    suffix = fp.suffix.lower()
    if suffix in {".h", ".hpp"}:
        return "cpp"
    if suffix in {".py", ".gd", ".luau", ".slang", ".gdshader"}:
        return "script"
    if suffix == ".md" and _is_under_any(fp, doc_roots):
        return "md_section"
    return None


def _discover_targets(workspace_root: Path) -> List[Tuple[Path, str]]:
    """Walk workspace_root skipping hidden/build/vendor dirs and files > 1 MB."""
    if not workspace_root.is_dir():
        return []
    doc_roots = _configured_doc_dirs(workspace_root)
    targets: List[Tuple[Path, str]] = []
    seen: set[Path] = set()

    for dirpath, dirnames, filenames in os.walk(workspace_root):
        dirnames[:] = sorted(
            d for d in dirnames
            if (not d.startswith(".")) and (d.lower() not in _SKIP_DIRS)
        )
        dp = Path(dirpath)
        for fn in sorted(filenames):
            fp = dp / fn
            kind = _classify_kind(fp, doc_roots)
            if not kind or fp in seen or not _is_within_size_limit(fp):
                continue
            seen.add(fp)
            targets.append((fp, kind))

    return targets


def _target_kind_for_file(workspace_root: Path, file_path: Path) -> Optional[str]:
    try:
        rel = file_path.resolve().relative_to(workspace_root.resolve())
    except (OSError, ValueError):
        return None
    for part in rel.parts[:-1]:
        if part.startswith(".") or part.lower() in _SKIP_DIRS:
            return None
    if not _is_within_size_limit(file_path):
        return None
    return _classify_kind(file_path, _configured_doc_dirs(workspace_root))


def parse_cpp_header(path: Path, rel_path: str) -> List[Tuple[str, str, str, str, int, str, str]]:
    # shortcut: regex header parser skips complex multi-line templates; upgrade to tree-sitter only if missed declarations become frequent.
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    rows: List[Tuple[str, str, str, str, int, str, str]] = []
    tags = _tags_from_rel(rel_path, "cpp")
    lines = text.splitlines()
    brace_depth = 0
    current: Optional[Dict[str, Any]] = None

    def _flush(cur: Dict[str, Any]) -> None:
        head = f"{cur['kind']} {cur['name']}"
        if cur["base"]:
            head += f": {cur['base']}"
        summary = f"{head} ({rel_path}:L{cur['line']})"
        if cur["methods"]:
            summary += " | methods: " + ", ".join(cur["methods"][:16])
        rows.append((cur["name"], cur["name"].lower(), "cpp", rel_path, cur["line"], tags, summary[:1200]))

    for idx, raw in enumerate(lines, start=1):
        line = raw.split("//", 1)[0]
        stripped = line.strip()
        if not stripped:
            continue

        if current is None:
            m = _CPP_TYPE_RE.match(line)
            if m and not stripped.endswith(";"):
                tkind, tname, tbase = m.group(1), m.group(2), (m.group(3) or "").strip()
                if tname not in {"class", "struct", "enum"}:
                    current = {
                        "kind": tkind,
                        "name": tname,
                        "base": tbase,
                        "line": idx,
                        "depth": brace_depth,
                        "entered": False,
                        "methods": [],
                        "seen_methods": set(),
                    }
        else:
            if current["entered"] and brace_depth == current["depth"] + 1 and not current["kind"].startswith("enum"):
                mm = _CPP_METHOD_RE.match(line)
                if mm:
                    mname = mm.group(1)
                    if mname not in _SKIP_METHODS and mname not in current["seen_methods"] and not mname.startswith("operator"):
                        current["seen_methods"].add(mname)
                        if len(current["methods"]) < 16:
                            current["methods"].append(mname)

        opens = line.count("{")
        closes = line.count("}")
        if current is not None and opens > 0:
            current["entered"] = True
        brace_depth += opens - closes
        if brace_depth < 0:
            brace_depth = 0
        if current is not None:
            if not current["entered"] and stripped.endswith(";"):
                current = None
            elif current["entered"] and brace_depth <= current["depth"]:
                _flush(current)
                current = None

    if current is not None:
        _flush(current)
    return rows


def parse_script_file(path: Path, rel_path: str) -> List[Tuple[str, str, str, str, int, str, str]]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    tags = _tags_from_rel(rel_path, "script")
    if path.suffix.lower() == ".py":
        rows: List[Tuple[str, str, str, str, int, str, str]] = []
        top_funcs: List[str] = []
        seen_top: set[str] = set()
        current_cls: Optional[Dict[str, Any]] = None

        def _flush_py(cur: Dict[str, Any]) -> None:
            head = f"class {cur['name']}" + (f"({cur['base']})" if cur["base"] else "")
            summary = f"{head} ({rel_path}:L{cur['line']})"
            if cur["methods"]:
                summary += " | methods: " + ", ".join(cur["methods"][:16])
            rows.append((cur["name"], cur["name"].lower(), "script", rel_path, cur["line"], tags, summary[:1200]))

        for idx, raw in enumerate(text.splitlines(), start=1):
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            indent = len(raw) - len(raw.lstrip(" "))
            if current_cls is not None and indent == 0:
                _flush_py(current_cls)
                current_cls = None
            mc = _PY_CLASS_RE.match(raw) if indent == 0 else None
            if mc:
                current_cls = {
                    "name": mc.group(1),
                    "base": (mc.group(2) or "").strip(),
                    "line": idx,
                    "methods": [],
                    "seen": set(),
                }
                continue
            md = _PY_DEF_RE.match(raw)
            if md:
                fn = md.group(1)
                if current_cls is not None and indent > 0:
                    if fn not in current_cls["seen"] and len(current_cls["methods"]) < 16:
                        current_cls["seen"].add(fn)
                        current_cls["methods"].append(fn)
                elif indent == 0 and fn not in seen_top and len(top_funcs) < 16:
                    seen_top.add(fn)
                    top_funcs.append(fn)

        if current_cls is not None:
            _flush_py(current_cls)
        if top_funcs or not rows:
            sym = path.stem
            summary = f"script {sym} ({rel_path}:L1)" + (f" | funcs: {', '.join(top_funcs)}" if top_funcs else "")
            rows.append((sym, sym.lower(), "script", rel_path, 1, tags, summary[:1200]))
        return rows

    symbol = path.stem
    extends = ""
    funcs: List[str] = []
    seen: set[str] = set()
    for raw in text.splitlines():
        mc = _GD_CLASS_RE.match(raw)
        if mc:
            if raw.lstrip().startswith("class_name"):
                symbol = mc.group(1)
            else:
                extends = mc.group(1)
        mf = _SCRIPT_FUNC_RE.match(raw)
        if mf:
            fn = mf.group(1)
            if fn not in _SKIP_METHODS and fn not in seen and len(funcs) < 16:
                seen.add(fn)
                funcs.append(fn)
    if "compute_main" in text and "compute_main" not in seen:
        funcs.append("compute_main")
    summary = f"script {symbol}" + (f" extends {extends}" if extends else "") + f" ({rel_path}:L1)"
    if funcs:
        summary += " | funcs: " + ", ".join(funcs)
    return [(symbol, symbol.lower(), "script", rel_path, 1, tags, summary[:1200])]


def parse_markdown_sections(path: Path, rel_path: str) -> List[Tuple[str, str, str, str, int, str, str]]:
    # shortcut: caps markdown section summaries at 1500 chars (~375 tokens); read cited line range for full table.
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    lines = text.splitlines()
    tags_base = _tags_from_rel(rel_path, "md_section")
    headings: List[Tuple[int, int, str]] = []
    for i, ln in enumerate(lines, start=1):
        m = _MD_HEADING_RE.match(ln)
        if m:
            headings.append((i, len(m.group(1)), m.group(2).strip()))

    rows: List[Tuple[str, str, str, str, int, str, str]] = []
    for idx, (start_line, level, title) in enumerate(headings):
        if level == 1:
            continue
        end_line = len(lines)
        has_h3_child = False
        for next_line, next_level, _ in headings[idx + 1:]:
            if next_level <= level:
                end_line = next_line - 1
                break
            if level == 2 and next_level == 3:
                end_line = next_line - 1
                has_h3_child = True
                break

        body = "\n".join(lines[start_line:end_line]).strip()
        if level == 2 and has_h3_child and not body:
            continue
        if not body and level == 2:
            continue

        compact = re.sub(r"\s+", " ", body)
        symbol = title if level == 3 else f"{path.stem}::{title}"
        header = f"{symbol} ({rel_path}:L{start_line}-L{end_line})"
        budget = max(80, 1500 - len(header) - 3)
        snippet = compact[:budget] + ("..." if len(compact) > budget else "")
        summary = f"{header}: {snippet}" if snippet else header
        extra_tags = set(tags_base.split(","))
        for tok in _TOKEN_RE.findall(title.lower()):
            if len(tok) >= 3:
                extra_tags.add(tok)
        rows.append((symbol, symbol.lower(), "md_section", rel_path, start_line, ",".join(sorted(extra_tags)[:20]), summary))
    return rows


def _parse_file(path: Path, rel_path: str, kind: str) -> List[Tuple[str, str, str, str, int, str, str]]:
    if kind == "cpp":
        return parse_cpp_header(path, rel_path)
    if kind == "script":
        return parse_script_file(path, rel_path)
    if kind == "md_section":
        return parse_markdown_sections(path, rel_path)
    return []


def sync_workspace_index(workspace_root: Path) -> Dict[str, int]:
    """Incrementally sync C++/C headers, scripts, and Markdown docs into SQLite (preserves BP/asset rows)."""
    if not workspace_root.is_dir():
        return {"updated": 0, "removed": 0, "unchanged": 0}
    db_path = index_db_path(workspace_root)
    conn = _connect(db_path)
    try:
        existing = {
            row[0]: float(row[1])
            for row in conn.execute("SELECT path, mtime FROM files WHERE kind NOT IN ('bp','wbp','abp','da')").fetchall()
        }
        targets = _discover_targets(workspace_root)
        live_rels: set[str] = set()
        updated = 0
        unchanged = 0

        for fp, kind in targets:
            rel = _norm_rel(fp, workspace_root)
            live_rels.add(rel)
            try:
                mtime = fp.stat().st_mtime
            except OSError:
                continue
            prev_mtime = existing.get(rel)
            if prev_mtime is not None and abs(prev_mtime - mtime) < 1e-6:
                unchanged += 1
                continue
            parsed = _parse_file(fp, rel, kind)
            conn.execute("DELETE FROM symbols WHERE path = ?", (rel,))
            if parsed:
                conn.executemany(
                    "INSERT OR REPLACE INTO symbols(symbol, symbol_lower, kind, path, line_no, tags, summary, detail) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, '')",
                    parsed,
                )
            conn.execute("INSERT OR REPLACE INTO files(path, kind, mtime) VALUES (?, ?, ?)", (rel, kind, mtime))
            updated += 1

        removed = 0
        for stale_rel in set(existing.keys()) - live_rels:
            conn.execute("DELETE FROM symbols WHERE path = ?", (stale_rel,))
            conn.execute("DELETE FROM files WHERE path = ?", (stale_rel,))
            removed += 1

        conn.commit()
        return {"updated": updated, "removed": removed, "unchanged": unchanged}
    finally:
        conn.close()


def index_single_file(workspace_root: Path, file_path: Path) -> bool:
    """Re-parse and upsert a single file if it belongs to an indexed root."""
    if not workspace_root.is_dir() or not file_path.is_file():
        return False
    kind = _target_kind_for_file(workspace_root, file_path)
    if not kind:
        return False
    rel = _norm_rel(file_path, workspace_root)
    try:
        mtime = file_path.stat().st_mtime
    except OSError:
        return False
    parsed = _parse_file(file_path, rel, kind)
    conn = _connect(index_db_path(workspace_root))
    try:
        conn.execute("DELETE FROM symbols WHERE path = ?", (rel,))
        if parsed:
            conn.executemany(
                "INSERT OR REPLACE INTO symbols(symbol, symbol_lower, kind, path, line_no, tags, summary, detail) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, '')",
                parsed,
            )
        conn.execute("INSERT OR REPLACE INTO files(path, kind, mtime) VALUES (?, ?, ?)", (rel, kind, mtime))
        conn.commit()
        return True
    finally:
        conn.close()


def upsert_blueprints(workspace_root: Path, rows: List[Dict[str, Any]]) -> int:
    """Upsert Blueprint/DataAsset rows while preserving non-empty deep 'detail' on shallow re-dumps."""
    if not rows:
        return 0
    conn = _connect(index_db_path(workspace_root))
    try:
        count = 0
        for row in rows:
            sym = str(row.get("symbol", "")).strip()
            asset_path = str(row.get("asset_path", "")).strip()
            if not sym or not asset_path:
                continue
            kind = str(row.get("kind", "bp")).lower()
            if kind not in {"bp", "wbp", "abp", "da"}:
                kind = "bp"
            tags_val = row.get("tags", "")
            tags = ",".join(str(t).lower() for t in tags_val) if isinstance(tags_val, list) else str(tags_val).lower()
            summary = str(row.get("summary", "")).strip()
            detail = str(row.get("detail", "")).strip()
            mtime = float(row.get("mtime", 0.0) or 0.0)
            conn.execute(
                """
                INSERT INTO symbols(symbol, symbol_lower, kind, path, line_no, tags, summary, detail)
                VALUES (?, ?, ?, ?, 0, ?, ?, ?)
                ON CONFLICT(symbol, path, line_no) DO UPDATE SET
                    kind = excluded.kind,
                    tags = CASE WHEN excluded.tags != '' THEN excluded.tags ELSE symbols.tags END,
                    summary = CASE WHEN excluded.summary != '' THEN excluded.summary ELSE symbols.summary END,
                    detail = CASE WHEN excluded.detail != '' THEN excluded.detail ELSE symbols.detail END
                """,
                (sym, sym.lower(), kind, asset_path, tags, summary, detail),
            )
            conn.execute("INSERT OR REPLACE INTO files(path, kind, mtime) VALUES (?, ?, ?)", (asset_path, kind, mtime))
            count += 1
        conn.commit()
        return count
    finally:
        conn.close()


def query_index(
    workspace_root: Path,
    query: str = "",
    symbols: Optional[List[str]] = None,
    kinds: Optional[List[str]] = None,
    pvs_tags: Optional[List[str]] = None,
    limit: int = 8,
) -> List[Dict[str, Any]]:
    """Query the local SQLite auto-index (exact symbols first, then keyword/tag scoring)."""
    db_path = index_db_path(workspace_root)
    if not db_path.is_file():
        return []
    kind_filter = {k.lower() for k in (kinds or []) if k}
    sym_keys = [s.strip().lower() for s in (symbols or []) if s and s.strip()]
    q_tokens = [t.lower() for t in _TOKEN_RE.findall(query or "") if len(t) >= 2]
    tag_filter = {t.strip().lower() for t in (pvs_tags or []) if t and t.strip()}
    if not sym_keys and not q_tokens and not tag_filter:
        return []

    conn = _connect(db_path)
    try:
        results: List[Dict[str, Any]] = []
        seen_keys: set[Tuple[str, str, int]] = set()

        def _fmt(row: Tuple[Any, ...]) -> Dict[str, Any]:
            sym, kind, path, line_no, tags, summary, detail = row
            text = summary + (f" | {detail}" if detail else "")
            return {
                "symbol": sym,
                "kind": kind,
                "path": path,
                "line_no": int(line_no),
                "tags": [t for t in str(tags).split(",") if t],
                "text": text,
            }

        exact_targets = list(dict.fromkeys(sym_keys + q_tokens))
        if exact_targets:
            placeholders = ",".join("?" for _ in exact_targets)
            sql = (
                f"SELECT symbol, kind, path, line_no, tags, summary, detail FROM symbols "
                f"WHERE symbol_lower IN ({placeholders})"
            )
            params: List[Any] = list(exact_targets)
            if kind_filter:
                kp = ",".join("?" for _ in kind_filter)
                sql += f" AND kind IN ({kp})"
                params.extend(sorted(kind_filter))
            for row in conn.execute(sql, params).fetchall():
                key = (row[0], row[2], int(row[3]))
                if key not in seen_keys:
                    seen_keys.add(key)
                    results.append(_fmt(row))
                    if len(results) >= limit:
                        return results

        if (q_tokens or tag_filter) and len(results) < limit:
            sql = "SELECT symbol, kind, path, line_no, tags, summary, detail FROM symbols"
            params = []
            if kind_filter:
                kp = ",".join("?" for _ in kind_filter)
                sql += f" WHERE kind IN ({kp})"
                params.extend(sorted(kind_filter))
            scored: List[Tuple[float, Tuple[Any, ...]]] = []
            for row in conn.execute(sql, params).fetchall():
                key = (row[0], row[2], int(row[3]))
                if key in seen_keys:
                    continue
                sym_l = row[0].lower()
                tags_set = {t for t in str(row[4]).split(",") if t}
                sum_l = str(row[5]).lower()
                if tag_filter and not (tag_filter & tags_set):
                    continue
                score = 0.0
                for t in q_tokens:
                    if t in sym_l:
                        score += 4.0
                    elif t in tags_set:
                        score += 2.0
                    elif t in sum_l:
                        score += 1.0
                if tag_filter and not q_tokens:
                    score = float(len(tag_filter & tags_set))
                if score > 0:
                    scored.append((score, row))
            scored.sort(key=lambda item: (-item[0], item[1][0]))
            for _, row in scored[: limit - len(results)]:
                seen_keys.add((row[0], row[2], int(row[3])))
                results.append(_fmt(row))

        return results
    finally:
        conn.close()


def index_stats(workspace_root: Path) -> Dict[str, int]:
    db_path = index_db_path(workspace_root)
    if not db_path.is_file():
        return {}
    conn = _connect(db_path)
    try:
        return {str(k): int(v) for k, v in conn.execute("SELECT kind, COUNT(*) FROM symbols GROUP BY kind").fetchall()}
    finally:
        conn.close()


def _layer_sha256(path: Path) -> str:
    h = hashlib.sha256()
    if path.is_file():
        h.update(path.read_bytes())
    elif path.is_dir():
        for child in sorted(p for p in path.rglob("*") if p.is_file()):
            rel = child.relative_to(path).as_posix()
            h.update(rel.encode("utf-8"))
            h.update(b"\x00")
            h.update(child.read_bytes())
            h.update(b"\x00")
    return "sha256:" + h.hexdigest()


def audit_cartridge_reality(
    cartridge_dir: Path,
    repo_roots: List[Path],
    max_entry_tokens: int = 400,
) -> Dict[str, Any]:
    """Deterministic cartridge reality check: optional layer SHA256s, entry token size, and cited repo paths."""
    manifest_path = cartridge_dir / "manifest.json"
    sha_mismatches: List[str] = []
    oversized: List[Dict[str, Any]] = []
    missing_paths: List[str] = []

    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            manifest = {}
        for layer_name, expected in (manifest.get("layers") or {}).items():
            if not expected:
                continue
            actual = _layer_sha256(cartridge_dir / layer_name)
            if actual != expected:
                sha_mismatches.append(f"{layer_name}: expected {expected[:19]}... got {actual[:19]}...")

    entries_path = cartridge_dir / "knowledge" / "entries.jsonl"
    seen_missing: set[str] = set()
    if entries_path.is_file():
        for raw in entries_path.read_text(encoding="utf-8", errors="replace").splitlines():
            raw = raw.strip()
            if not raw:
                continue
            try:
                entry = json.loads(raw)
            except json.JSONDecodeError:
                continue
            tv = str(entry.get("typed_value", ""))
            est_tokens = (len(tv) + 3) // 4
            if est_tokens > max_entry_tokens:
                oversized.append({"entry_id": entry.get("entry_id", "?"), "tokens": est_tokens})
            for ref in _PATH_REF_RE.findall(tv):
                if any(ch in ref for ch in "*<>") or ref in seen_missing:
                    continue
                if repo_roots and not any((root / ref).exists() for root in repo_roots if root.is_dir()):
                    seen_missing.add(ref)
                    missing_paths.append(ref)

    return {
        "cartridge": cartridge_dir.name,
        "sha256_mismatches": sha_mismatches,
        "oversized_entries": oversized,
        "missing_paths": missing_paths,
        "ok": (not sha_mismatches) and (not oversized),
    }
