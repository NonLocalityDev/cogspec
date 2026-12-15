"""156-byte Split-Ring RegisterFile + deterministic C++/UE5 structural scope clicker."""
from __future__ import annotations

import re
import struct
import zlib
from dataclasses import dataclass
from typing import Dict, List, Tuple

ACCESS_NONE = 0
ACCESS_PUBLIC = 1
ACCESS_PROTECTED = 2
ACCESS_PRIVATE = 3

ACCESS_NAMES = {
    ACCESS_NONE: "none",
    ACCESS_PUBLIC: "public",
    ACCESS_PROTECTED: "protected",
    ACCESS_PRIVATE: "private",
}

GUARD_WITH_EDITOR = 1 << 0
GUARD_WITH_EDITORONLY_DATA = 1 << 1
GUARD_NOT_SHIPPING = 1 << 2
GUARD_AUTOMATION_TESTS = 1 << 3


@dataclass
class SplitRingRegisterFile:
    """Exact 156-byte CPU state register bank (64 B Ring-0 Read-Only + 92 B Ring-3 Banked Scratch)."""

    # Ring-0 System Registers (64 bytes packed)
    step_counter: int = 0
    file_id: int = 0
    line_id: int = 0
    brace_depth: int = 0
    paren_depth: int = 0
    access_mode: int = ACCESS_NONE
    guard_bitmask: int = 0
    guard_stack_depth: int = 0
    active_scope_hash: int = 0
    ring0_reserved_0: int = 0
    ring0_reserved_1: int = 0

    def __post_init__(self) -> None:
        # 4 isolated 20-byte skill scratch banks + 12-byte kernel trap/epistemic flags = 92 bytes
        self._skill_banks = [bytearray(20) for _ in range(4)]
        self._trap_flags = bytearray(12)

    def pack_156b(self) -> bytes:
        ring0 = struct.pack(
            "<IIIIIIIIIII20s",
            self.step_counter,
            self.file_id,
            self.line_id,
            max(0, self.brace_depth),
            max(0, self.paren_depth),
            self.access_mode,
            self.guard_bitmask,
            self.guard_stack_depth,
            self.active_scope_hash & 0xFFFFFFFF,
            self.ring0_reserved_0,
            self.ring0_reserved_1,
            b"\x00" * 20,
        )
        assert len(ring0) == 64
        ring3 = b"".join(self._skill_banks) + bytes(self._trap_flags)
        assert len(ring3) == 92
        frame = ring0 + ring3
        assert len(frame) == 156
        return frame

    def write_skill_scratch(self, slot_idx: int, offset: int, data: bytes) -> None:
        """Ring-3 isolated write: skill slot i cannot read or clobber skill slot j or Ring-0."""
        if not (0 <= slot_idx < 4):
            raise PermissionError(f"Invalid skill bank slot {slot_idx}")
        if offset < 0 or offset + len(data) > 20:
            raise PermissionError("Skill scratch write exceeds 20-byte isolated bank")
        self._skill_banks[slot_idx][offset : offset + len(data)] = data

    def read_skill_scratch(self, slot_idx: int) -> bytes:
        if not (0 <= slot_idx < 4):
            raise PermissionError(f"Invalid skill bank slot {slot_idx}")
        return bytes(self._skill_banks[slot_idx])

    def to_trace_dict(self) -> Dict[str, object]:
        active_guards: List[str] = []
        if self.guard_bitmask & GUARD_WITH_EDITOR:
            active_guards.append("WITH_EDITOR")
        if self.guard_bitmask & GUARD_WITH_EDITORONLY_DATA:
            active_guards.append("WITH_EDITORONLY_DATA")
        if self.guard_bitmask & GUARD_NOT_SHIPPING:
            active_guards.append("!UE_BUILD_SHIPPING")
        if self.guard_bitmask & GUARD_AUTOMATION_TESTS:
            active_guards.append("WITH_DEV_AUTOMATION_TESTS")
        return {
            "frame_bytes": 156,
            "step_counter": self.step_counter,
            "line_id": self.line_id,
            "brace_depth": self.brace_depth,
            "paren_depth": self.paren_depth,
            "access_mode": ACCESS_NAMES.get(self.access_mode, "unknown"),
            "active_guards": active_guards,
            "editoronly_data_scope": (
                "ALREADY_INSIDE_WITH_EDITORONLY_DATA"
                if (self.guard_bitmask & GUARD_WITH_EDITORONLY_DATA)
                else "UNGUARDED_SHIPPING_RUNTIME"
            ),
            "active_scope_hash": f"0x{self.active_scope_hash & 0xFFFFFFFF:08x}",
        }


_CLASS_RE = re.compile(r"\b(class|struct)\s+(?:[A-Z0-9_]+_API\s+)?([A-Za-z_][A-Za-z0-9_]*)")
_ACCESS_RE = re.compile(r"^\s*(public|protected|private)\s*:")


def scan_cpp_header_to_line(source: str, target_line_1based: int, file_id: int = 1) -> SplitRingRegisterFile:
    """Deterministic O(N) C++/UE5 structural clicker computing exact Ring-0 state at target_line."""
    reg = SplitRingRegisterFile(file_id=file_id)
    guard_stack: List[int] = []
    scope_stack: List[Tuple[str, int, int]] = []  # (name, brace_depth_at_entry, default_access)

    for idx, raw_line in enumerate(source.splitlines(), start=1):
        reg.step_counter += 1
        reg.line_id = idx
        stripped = raw_line.split("//", 1)[0].strip()

        # Preprocessor guard tracking
        if stripped.startswith("#if"):
            flag = 0
            if "WITH_EDITORONLY_DATA" in stripped:
                flag |= GUARD_WITH_EDITORONLY_DATA
            elif "WITH_EDITOR" in stripped:
                flag |= GUARD_WITH_EDITOR
            if "!UE_BUILD_SHIPPING" in stripped or "UE_BUILD_DEVELOPMENT" in stripped:
                flag |= GUARD_NOT_SHIPPING
            if "WITH_DEV_AUTOMATION_TESTS" in stripped:
                flag |= GUARD_AUTOMATION_TESTS
            guard_stack.append(flag)
        elif stripped.startswith("#endif") and guard_stack:
            guard_stack.pop()

        reg.guard_stack_depth = len(guard_stack)
        mask = 0
        for g in guard_stack:
            mask |= g
        reg.guard_bitmask = mask

        # Class/struct scope tracking
        m_cls = _CLASS_RE.search(stripped)
        if m_cls and not stripped.endswith(";"):
            kind, cname = m_cls.group(1), m_cls.group(2)
            default_acc = ACCESS_PRIVATE if kind == "class" else ACCESS_PUBLIC
            scope_stack.append((cname, reg.brace_depth + 1, default_acc))
            reg.access_mode = default_acc
            reg.active_scope_hash = zlib.crc32(cname.encode("utf-8"))

        # Explicit access specifier
        m_acc = _ACCESS_RE.match(stripped)
        if m_acc:
            spec = m_acc.group(1)
            reg.access_mode = {
                "public": ACCESS_PUBLIC,
                "protected": ACCESS_PROTECTED,
                "private": ACCESS_PRIVATE,
            }[spec]

        if idx == target_line_1based:
            break

        # Update brace/paren counters for subsequent lines
        reg.brace_depth += stripped.count("{") - stripped.count("}")
        reg.paren_depth += stripped.count("(") - stripped.count(")")
        while scope_stack and reg.brace_depth < scope_stack[-1][1]:
            scope_stack.pop()
        if not scope_stack:
            reg.access_mode = ACCESS_NONE
            reg.active_scope_hash = 0
        else:
            reg.active_scope_hash = zlib.crc32(scope_stack[-1][0].encode("utf-8"))

    return reg
