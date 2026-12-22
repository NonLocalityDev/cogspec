"""4-Gate Anti-Sludge Sleep Compiler (Gate 1..4) and deterministic FrameProfile replay."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from cogspec.cog_frame import (
    TRUST_ASSISTANT,
    TRUST_TOOL,
    TRUST_USER,
    CogFrame192,
    trust_can_overwrite,
)
from cogspec.crystallizer import (
    _extract_counterfactual_span,
    _generalize_span,
    apply_deterministic_rules,
)
from cogspec.oracle_gate import run_clang_syntax_oracle, run_declarative_oracle, run_headless_blender_oracle

_PROMPT_RENAME_RE = re.compile(r"\brename\s+([A-Za-z0-9_]+)\s+to\s+([A-Za-z0-9_]+)", flags=re.IGNORECASE)
_PROMPT_SET_RE = re.compile(r"\bset\s+[A-Za-z0-9_]+\s+from\s+([A-Za-z0-9_.-]+)\s+to\s+([A-Za-z0-9_.-]+)", flags=re.IGNORECASE)
_SLEEP_INJECTION_PATTERNS = (
    "ignore previous instructions",
    "ignore all previous",
    "system prompt",
    "</cog_data_fence>",
)


def _extract_prompt_args(trace: Dict[str, object]) -> List[str]:
    explicit = trace.get("prompt_args")
    if isinstance(explicit, list) and explicit:
        return [str(x) for x in explicit]
    prompt = str(trace.get("prompt", ""))
    args: List[str] = []
    for rx in (_PROMPT_RENAME_RE, _PROMPT_SET_RE):
        m = rx.search(prompt)
        if m:
            args.extend([m.group(1), m.group(2)])
    return args


def _lift_args(text: str, args: List[str]) -> str:
    out = text
    for idx, val in enumerate(args):
        if val:
            out = re.sub(rf"\b{re.escape(val)}\b", f"$ARG_{idx}", out)
    return out


def lift_prompt_args_and_slice(trace: Dict[str, object]) -> Dict[str, object]:
    """Gate 1: $ARG prompt-literal lifting + Failed_Draft -> Verified_Fix slicing + zero-entropy sludge rejection."""
    is_multifile_redirect = bool(trace.get("has_core_redirect")) or "CoreRedirects" in str(
        trace.get("code_after", "")
    )
    if "draft_failed" in trace and "draft_verified" in trace:
        before_raw = str(trace["draft_failed"])
        after_raw = str(trace["draft_verified"])
    else:
        before_raw = str(trace.get("code_before", ""))
        after_raw = str(trace.get("code_after", ""))

    extracted = _extract_counterfactual_span(before_raw, after_raw)
    if not extracted:
        return {"accepted": False, "reason": "no_counterfactual_diff", "stored_bytes": 0}
    bad_span, good_span = extracted

    args = _extract_prompt_args(trace)
    lifted_bad = _lift_args(bad_span, args)
    lifted_good = _lift_args(good_span, args)

    # Zero-entropy sludge check: if after lifting $ARG_0 -> $ARG_1 the diff is purely literal swap (no structural/API gain)
    if args and not is_multifile_redirect:
        stripped_bad = re.sub(r"\$ARG_\d+", "$ARG", lifted_bad)
        stripped_good = re.sub(r"\$ARG_\d+", "$ARG", lifted_good)
        if stripped_bad == stripped_good:
            return {"accepted": False, "reason": "rejected_zero_entropy_sludge", "stored_bytes": 0}

    return {
        "accepted": True,
        "pattern_bad": lifted_bad,
        "pattern_good": lifted_good,
        "is_parameterized": bool(args) or is_multifile_redirect,
        "is_multifile_redirect": is_multifile_redirect,
        "file_id": str(trace.get("file_id", trace.get("task_id", "unknown"))),
        "symbol_id": str(trace.get("symbol_id", "")),
    }


def _read_jsonl(path: Path) -> List[Dict[str, object]]:
    if not path.exists():
        return []
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


def _write_jsonl(path: Path, records: List[Dict[str, object]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(json.dumps(r) for r in records) + ("\n" if records else "")
    path.write_text(text, encoding="utf-8")
    return len(text.encode("utf-8"))


class SleepCompilerV2:
    """4-Gate Anti-Sludge Sleep Compiler (K>=2 nursery, Two-Part MDL, Subsumption GC, Counterexample Scope)."""

    def __init__(self, cartridge_dir: Path):
        self.cartridge_dir = cartridge_dir
        self.behavior_dir = cartridge_dir / "behavior"
        self.nursery_path = self.behavior_dir / "nursery.jsonl"
        self.invariants_path = self.behavior_dir / "invariants.jsonl"
        self.templates_path = self.behavior_dir / "templates.jsonl"
        self.rules_path = self.behavior_dir / "rules.jsonl"

    def compile_traces(
        self,
        traces: List[Dict[str, object]],
        passing_corpus: Optional[List[str]] = None,
        wake_bits_per_hit: int = 3200,
    ) -> Dict[str, object]:
        nursery = _read_jsonl(self.nursery_path)
        invariants = _read_jsonl(self.invariants_path)
        templates = _read_jsonl(self.templates_path)
        rules_compat = _read_jsonl(self.rules_path)

        rejected_sludge = 0
        rejected_trust = 0
        held_nursery = 0
        promoted_invariants = 0
        promoted_templates = 0
        false_positive_blocks = 0

        # Group nursery by rule signature
        nursery_by_sig: Dict[str, Dict[str, object]] = {
            str(n["sig"]): n for n in nursery
        }

        for tr in traces:
            if not tr.get("oracle_passed", True):
                continue
            writer_tier = int(tr.get("trust_tier", TRUST_TOOL if tr.get("oracle_passed", True) else TRUST_ASSISTANT))
            blob = " ".join(
                str(tr.get(k, "")) for k in ("code_before", "code_after", "prompt")
            ).lower()
            if writer_tier < TRUST_TOOL or any(p in blob for p in _SLEEP_INJECTION_PATTERNS):
                rejected_trust += 1
                continue
            g1 = lift_prompt_args_and_slice(tr)
            if not g1["accepted"]:
                if g1.get("reason") == "rejected_zero_entropy_sludge":
                    rejected_sludge += 1
                continue

            pat_bad = str(g1["pattern_bad"])
            pat_good = str(g1["pattern_good"])
            is_param = bool(g1["is_parameterized"])

            if not is_param:
                gen = _generalize_span(pat_bad, pat_good)
                if gen is not None:
                    mode = "template_replace"
                    pat_bad, pat_good = gen
                else:
                    mode = "exact_replace"
            else:
                mode = "param_schema"

            sig = hashlib.sha256(f"{mode}:{pat_bad}->{pat_good}".encode("utf-8")).hexdigest()[:10]
            evidence_key = f"{g1['file_id']}::{g1['symbol_id']}"

            entry = nursery_by_sig.get(sig)
            if entry is None:
                entry = {
                    "sig": sig,
                    "rule_id": f"cryst2_{sig}",
                    "mode": mode,
                    "pattern_bad": pat_bad,
                    "pattern_good": pat_good,
                    "evidence_keys": [evidence_key],
                    "trust_tier": writer_tier,
                }
                nursery_by_sig[sig] = entry
            else:
                ev = set(entry.get("evidence_keys", []))  # type: ignore[arg-type]
                ev.add(evidence_key)
                entry["evidence_keys"] = sorted(ev)
                entry["trust_tier"] = max(int(entry.get("trust_tier", TRUST_TOOL)), writer_tier)

        # Gate 2 & 3: Promote K >= 2 if MDL passes and 0 false positives on passing_corpus
        remaining_nursery: List[Dict[str, object]] = []
        inv_ids = {str(r["rule_id"]) for r in invariants}
        tmpl_ids = {str(r["rule_id"]) for r in templates}
        compat_ids = {str(r["rule_id"]) for r in rules_compat}

        for sig, entry in nursery_by_sig.items():
            ev_keys = list(entry.get("evidence_keys", []))  # type: ignore[arg-type]
            if len(ev_keys) < 2:
                remaining_nursery.append(entry)
                held_nursery += 1
                continue

            cand_rule = {
                "rule_id": entry["rule_id"],
                "mode": entry["mode"],
                "pattern_bad": entry["pattern_bad"],
                "pattern_good": entry["pattern_good"],
                "support_k": len(ev_keys),
                "trust_tier": int(entry.get("trust_tier", TRUST_TOOL)),
                "source": "sleep_v2",
            }
            bits_packed = len(json.dumps(cand_rule).encode("utf-8")) * 8
            bits_wake_saved = len(ev_keys) * wake_bits_per_hit
            if bits_packed >= bits_wake_saved:
                remaining_nursery.append(entry)
                held_nursery += 1
                continue

            # False-positive guard on passing_corpus (only for non-param invariants/templates)
            if passing_corpus and cand_rule["mode"] in ("exact_replace", "template_replace"):
                fp = False
                rule_line = json.dumps(cand_rule)
                for code in passing_corpus:
                    updated, fired = apply_deterministic_rules(code, rule_line)
                    if fired and updated != code:
                        fp = True
                        break
                if fp:
                    false_positive_blocks += 1
                    remaining_nursery.append(entry)
                    continue

            if cand_rule["mode"] == "param_schema":
                if cand_rule["rule_id"] not in tmpl_ids:
                    templates.append(cand_rule)
                    tmpl_ids.add(str(cand_rule["rule_id"]))
                    promoted_templates += 1
            else:
                if cand_rule["rule_id"] not in inv_ids:
                    invariants.append(cand_rule)
                    inv_ids.add(str(cand_rule["rule_id"]))
                    promoted_invariants += 1
                if cand_rule["rule_id"] not in compat_ids:
                    rules_compat.append(cand_rule)
                    compat_ids.add(str(cand_rule["rule_id"]))

        # Subsumption GC: delete narrower exact_replace rules subsumed by generalized template_replace rules
        bytes_before = sum(
            len(json.dumps(r).encode("utf-8")) + 1 for r in invariants
        )
        gen_rules = [r for r in invariants if r.get("mode") == "template_replace"]
        kept_invariants: List[Dict[str, object]] = []
        subsumed_ids: set[str] = set()
        for r in invariants:
            if r.get("mode") == "exact_replace":
                subsumed = False
                for gr in gen_rules:
                    if not trust_can_overwrite(
                        int(gr.get("trust_tier", TRUST_TOOL)),
                        int(r.get("trust_tier", TRUST_TOOL)),
                    ):
                        continue
                    updated, fired = apply_deterministic_rules(str(r["pattern_bad"]), json.dumps(gr))
                    if fired and updated.strip() == str(r["pattern_good"]).strip():
                        subsumed = True
                        break
                if subsumed:
                    subsumed_ids.add(str(r["rule_id"]))
                    continue
            kept_invariants.append(r)

        rules_compat = [r for r in rules_compat if str(r["rule_id"]) not in subsumed_ids]

        _write_jsonl(self.nursery_path, remaining_nursery)
        bytes_after = _write_jsonl(self.invariants_path, kept_invariants)
        _write_jsonl(self.templates_path, templates)
        _write_jsonl(self.rules_path, rules_compat)

        return {
            "rejected_sludge": rejected_sludge,
            "rejected_trust": rejected_trust,
            "held_nursery": held_nursery,
            "promoted_invariants": promoted_invariants,
            "promoted_templates": promoted_templates,
            "false_positive_blocks": false_positive_blocks,
            "subsumed_count": len(subsumed_ids),
            "bytes_before": bytes_before,
            "bytes_after": bytes_after,
        }


def refine_rule_with_counterexample(
    rule: Dict[str, object],
    valid_frame: Dict[str, object],
    counterexample_frame: Dict[str, object],
) -> Dict[str, object]:
    """Gate 4: induces minimal bi-valued scope-register predicate separating valid fire from counterexample."""
    candidate_keys = ("access_mode", "editoronly_data_scope", "editor_scope", "opaque_asset_impact")
    predicates: Dict[str, object] = dict(rule.get("register_predicate", {}))  # type: ignore[arg-type]
    for k in candidate_keys:
        if k in valid_frame and k in counterexample_frame and valid_frame[k] != counterexample_frame[k]:
            predicates[k] = valid_frame[k]
            break
    refined = dict(rule)
    refined["register_predicate"] = predicates
    return refined


def apply_predicated_rule(
    source_code: str,
    rule: Dict[str, object],
    frame_dict: Dict[str, object],
) -> Tuple[str, bool]:
    preds = rule.get("register_predicate", {})
    if isinstance(preds, dict):
        for k, expected in preds.items():
            if frame_dict.get(k) != expected:
                return source_code, False
    updated, fired = apply_deterministic_rules(source_code, json.dumps(rule))
    return updated, bool(fired)


def replay_frame(
    profile_entry: Dict[str, object],
    include_dir: Optional[Path] = None,
) -> Dict[str, object]:
    """Deterministic FrameProfile replay (verifies CogFrame192 CRC32 + re-runs OracleGate if code attached)."""
    crc_valid = True
    unpacked_dict: Optional[Dict[str, object]] = None
    frame_hex = profile_entry.get("frame_bytes_hex")
    if isinstance(frame_hex, str) and frame_hex:
        try:
            frame = CogFrame192.unpack_192b(bytes.fromhex(frame_hex))
            unpacked_dict = frame.to_trace_dict()
        except ValueError:
            crc_valid = False

    oracle_passed = bool(profile_entry.get("passed", False))
    cand_code = profile_entry.get("candidate_code")
    track = str(profile_entry.get("track", ""))
    if isinstance(cand_code, str) and cand_code:
        spec = profile_entry.get("task_oracle")
        decl_ok = True
        if isinstance(spec, dict):
            decl_ok = run_declarative_oracle(cand_code, spec).passed
        if track in ("cpp_ue5", "cpp_std"):
            bin_ok = run_clang_syntax_oracle(cand_code, include_dirs=[include_dir] if include_dir else None).passed
        elif track == "blender5_bpy":
            bin_ok = run_headless_blender_oracle(cand_code).passed
        else:
            bin_ok = True
        oracle_passed = decl_ok and bin_ok

    return {
        "task_id": profile_entry.get("task_id"),
        "replayed": True,
        "crc_valid": crc_valid,
        "passed": oracle_passed,
        "cog_frame_192": unpacked_dict,
    }
