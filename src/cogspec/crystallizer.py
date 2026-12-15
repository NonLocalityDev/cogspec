"""Sleep-time exhaust crystallizer: distills verified fix traces into 0-token deterministic CPU rules."""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

KEYWORDS_AND_APIS = {
    # C++ keywords & primitives
    "bool", "char", "class", "const", "constexpr", "double", "else", "enum",
    "explicit", "extern", "false", "float", "for", "friend", "if", "inline",
    "int", "int8", "int16", "int32", "int64", "uint8", "uint16", "uint32", "uint64",
    "long", "mutable", "namespace", "new", "delete", "noexcept", "nullptr",
    "operator", "override", "private", "protected", "public", "return", "short",
    "signed", "sizeof", "static", "struct", "switch", "template", "this", "true",
    "typedef", "typename", "union", "unsigned", "using", "virtual", "void",
    "volatile", "while", "endif", "ifdef", "ifndef", "define", "include",
    # UE5 macros, templates, and engine classes
    "UCLASS", "USTRUCT", "UPROPERTY", "UFUNCTION", "GENERATED_BODY",
    "TObjectPtr", "TWeakObjectPtr", "TSoftObjectPtr", "TSubclassOf",
    "FString", "FName", "FText",
    "BlueprintReadOnly", "BlueprintReadWrite", "EditAnywhere", "VisibleAnywhere",
    "Category", "meta", "AllowPrivateAccess",
    "WITH_EDITOR", "WITH_EDITORONLY_DATA", "UE_BUILD_SHIPPING",
    "AActor", "UObject", "UDataAsset",
    "UStaticMeshComponent", "USkeletalMeshComponent", "UAudioComponent", "UBillboardComponent",
    # Python / Blender keywords and APIs
    "and", "as", "assert", "break", "continue", "def", "del", "elif", "except",
    "finally", "from", "global", "import", "in", "is", "lambda", "nonlocal",
    "not", "or", "pass", "raise", "try", "with", "yield", "True", "False", "None",
    "bpy", "context", "scene", "cycles", "eevee", "render", "gpu", "bgl",
}

_STRING_LIT_RE = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'')
_IDENT_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
_PLACEHOLDER_RE = re.compile(r"(\$ID_\d+)")


def _strip_string_literals(text: str) -> str:
    return _STRING_LIT_RE.sub(" ", text)


def _replace_outside_quotes(text: str, mapping: Dict[str, str]) -> str:
    if not mapping:
        return text
    parts = _STRING_LIT_RE.split(text)
    lits = _STRING_LIT_RE.findall(text)
    ident_pat = re.compile(
        r"\b(" + "|".join(re.escape(k) for k in sorted(mapping.keys(), key=len, reverse=True)) + r")\b"
    )
    out: List[str] = []
    for idx, seg in enumerate(parts):
        out.append(ident_pat.sub(lambda m: mapping[m.group(1)], seg))
        if idx < len(lits):
            out.append(lits[idx])
    return "".join(out)


def _generalize_span(bad_span: str, good_span: str) -> Optional[Tuple[str, str]]:
    """Anti-unifies unchanged non-keyword identifiers into $ID_0, $ID_1, ..."""
    bad_no_str = _strip_string_literals(bad_span)
    good_no_str = _strip_string_literals(good_span)

    good_idents = {m.group(0) for m in _IDENT_RE.finditer(good_no_str)}
    ordered_shared: List[str] = []
    seen = set()
    for m in _IDENT_RE.finditer(bad_no_str):
        ident = m.group(0)
        if ident in seen or ident in KEYWORDS_AND_APIS:
            continue
        if ident in good_idents:
            seen.add(ident)
            ordered_shared.append(ident)

    if not ordered_shared:
        return None

    mapping = {ident: f"$ID_{i}" for i, ident in enumerate(ordered_shared)}
    return _replace_outside_quotes(bad_span, mapping), _replace_outside_quotes(good_span, mapping)


def _compile_template_regex(pattern_bad: str) -> re.Pattern[str]:
    tokens = _PLACEHOLDER_RE.split(pattern_bad)
    seen_ids: set[str] = set()
    parts: List[str] = [r"^(?P<indent>[ \t]*)"]
    for tok in tokens:
        if not tok:
            continue
        if tok.startswith("$ID_") and tok[4:].isdigit():
            idx = tok[4:]
            if idx not in seen_ids:
                seen_ids.add(idx)
                parts.append(f"(?P<id{idx}>[A-Za-z_][A-Za-z0-9_]*)")
            else:
                parts.append(f"(?P=id{idx})")
        else:
            escaped_lines = [re.escape(seg) for seg in tok.split("\n")]
            parts.append(r"\r?\n[ \t]*".join(escaped_lines))
    return re.compile("".join(parts), flags=re.MULTILINE)


def _apply_template_rule(updated: str, rule: Dict[str, str]) -> Tuple[str, bool]:
    pattern_bad = rule["pattern_bad"]
    pattern_good = rule["pattern_good"]
    rx = _compile_template_regex(pattern_bad)
    changed = False
    first_good_line = pattern_good.splitlines()[0].strip() if pattern_good.startswith("#if ") else None

    def _repl(m: re.Match[str]) -> str:
        nonlocal changed
        captures = {k: v for k, v in m.groupdict().items() if k.startswith("id")}
        for val in captures.values():
            if val in KEYWORDS_AND_APIS:
                return m.group(0)

        if first_good_line is not None:
            prev_nl = updated.rfind("\n", 0, m.start())
            if prev_nl != -1:
                prev_start = updated.rfind("\n", 0, prev_nl)
                prev_line = updated[(prev_start + 1 if prev_start != -1 else 0) : prev_nl].strip()
                if prev_line == first_good_line:
                    return m.group(0)

        indent = m.group("indent") or ""
        rendered = pattern_good
        for k, val in captures.items():
            idx = k[2:]
            rendered = rendered.replace(f"$ID_{idx}", val)

        formatted_lines: List[str] = []
        for line in rendered.splitlines():
            stripped = line.strip()
            if not stripped:
                formatted_lines.append("")
            elif stripped.startswith("#"):
                formatted_lines.append(stripped)
            else:
                formatted_lines.append(f"{indent}{stripped}")
        changed = True
        return "\n".join(formatted_lines)

    new_text = rx.sub(_repl, updated)
    return new_text, changed


def apply_deterministic_rules(source_code: str, rules_jsonl: str) -> Tuple[str, List[str]]:
    """Zero-layer deterministic CPU bypass: applies crystallized witness rewrites in nanoseconds."""
    applied: List[str] = []
    updated = source_code
    for line in rules_jsonl.splitlines():
        if not line.strip():
            continue
        rule = json.loads(line)
        mode = rule.get("mode")
        if mode == "exact_replace":
            bad = rule["pattern_bad"]
            good = rule["pattern_good"]
            if bad in updated:
                updated = updated.replace(bad, good)
                applied.append(rule["rule_id"])
        elif mode == "template_replace":
            updated, did_change = _apply_template_rule(updated, rule)
            if did_change:
                applied.append(rule["rule_id"])
    return updated, applied


def _extract_counterfactual_span(before_text: str, after_text: str) -> Optional[Tuple[str, str]]:
    before_lines = before_text.splitlines()
    after_lines = after_text.splitlines()

    if len(before_lines) == len(after_lines):
        diffs = [
            (b.strip(), a.strip())
            for b, a in zip(before_lines, after_lines)
            if b.strip() != a.strip()
        ]
        if len(diffs) == 1:
            return diffs[0]

    # Trim common unchanged leading/trailing lines for compact multi-line rewrites (e.g. #if guards)
    start = 0
    while (
        start < len(before_lines)
        and start < len(after_lines)
        and before_lines[start].strip() == after_lines[start].strip()
    ):
        start += 1

    end_b = len(before_lines)
    end_a = len(after_lines)
    while (
        end_b > start
        and end_a > start
        and before_lines[end_b - 1].strip() == after_lines[end_a - 1].strip()
    ):
        end_b -= 1
        end_a -= 1

    bad_blk = [ln.strip() for ln in before_lines[start:end_b] if ln.strip()]
    good_blk = [ln.strip() for ln in after_lines[start:end_a] if ln.strip()]
    if 1 <= len(bad_blk) <= 4 and 1 <= len(good_blk) <= 6:
        bad_span = "\n".join(bad_blk)
        good_span = "\n".join(good_blk)
        if bad_span != good_span:
            return bad_span, good_span
    return None


def crystallize_traces(traces_path: Path, cartridge_dir: Path) -> int:
    """Extracts minimal counterfactual fixes from verified Wake traces into rules.jsonl."""
    rules_file = cartridge_dir / "behavior" / "rules.jsonl"
    existing_lines = (
        rules_file.read_text(encoding="utf-8").splitlines() if rules_file.exists() else []
    )
    existing_ids = {
        json.loads(ln)["rule_id"] for ln in existing_lines if ln.strip()
    }

    added = 0
    new_records: List[str] = []
    for raw in traces_path.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        trace: Dict[str, object] = json.loads(raw)
        if not trace.get("oracle_passed"):
            continue
        extracted = _extract_counterfactual_span(str(trace["code_before"]), str(trace["code_after"]))
        if not extracted:
            continue
        bad_span, good_span = extracted
        generalized = _generalize_span(bad_span, good_span)
        if generalized is not None:
            mode = "template_replace"
            pat_bad, pat_good = generalized
        else:
            mode = "exact_replace"
            pat_bad, pat_good = bad_span, good_span

        digest = hashlib.sha256(f"{mode}:{pat_bad}->{pat_good}".encode("utf-8")).hexdigest()[:8]
        rule_id = f"cryst_{digest}"
        if rule_id not in existing_ids:
            rec = {
                "rule_id": rule_id,
                "mode": mode,
                "pattern_bad": pat_bad,
                "pattern_good": pat_good,
                "source": "sleep_crystallizer",
            }
            new_records.append(json.dumps(rec))
            existing_ids.add(rule_id)
            added += 1

    if new_records:
        with open(rules_file, "a", encoding="utf-8") as fh:
            for rec_line in new_records:
                fh.write(rec_line + "\n")
    return added


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Usage: python3 -m cogspec.crystallizer <traces.jsonl> <cartridge.cgx>")
        sys.exit(1)
    count = crystallize_traces(Path(sys.argv[1]), Path(sys.argv[2]))
    print(f"Crystallized {count} new deterministic CPU rules.")
