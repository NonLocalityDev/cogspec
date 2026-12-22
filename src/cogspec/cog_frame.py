"""192-byte (3 x 64 B cache line) CogFrame192 split-ring hardware-style state frame."""
from __future__ import annotations

import json
import os
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from cogspec.register_file import (
    ACCESS_NAMES,
    ACCESS_NONE,
    GUARD_AUTOMATION_TESTS,
    GUARD_NOT_SHIPPING,
    GUARD_WITH_EDITOR,
    GUARD_WITH_EDITORONLY_DATA,
    SplitRingRegisterFile,
)

RING0_FMT = "<12I16s"      # 64 bytes (0x00..0x3F)
TRAP_FMT = "<3I"           # 12 bytes (0x90..0x9B) -> 64 + 80 + 12 = 156 B boundary
PROV_FMT = "<QIIHHIQI"     # 36 bytes (0x9C..0xBF) -> 156 + 36 = 192 B total

CONTRACT_VIOLATION_REDIRECT_REQUIRED = 1 << 0
CONTRACT_VIOLATION_PROTECTED_SINK = 1 << 1
CONTRACT_VIOLATION_ORACLE_FAILED = 1 << 2

TRUST_UNTRUSTED = 0
TRUST_ASSISTANT = 1
TRUST_TOOL = 2
TRUST_USER = 3
TRUST_NAMES = {
    TRUST_UNTRUSTED: "NONE",
    TRUST_ASSISTANT: "A",
    TRUST_TOOL: "T",
    TRUST_USER: "U",
}


def trust_can_overwrite(writer_tier: int, target_tier: int) -> bool:
    return writer_tier >= target_tier


ARENA_MIN_BYTES = 32768
ARENA_DEFAULT_BYTES = 131072
ARENA_MAX_BYTES = 4194304
_ARENA_INJECTION_PATTERNS = (
    "ignore previous instructions",
    "ignore all previous",
    "system prompt",
    "</cog_data_fence>",
)
_ARENA_MAX_SNAPSHOTS = 8


class SessionMemoryArena:
    """Bounded L2 working memory (32 KiB - 4 MiB) with U>T>A non-overwrite, LRU eviction, and CRC32 snapshots."""

    def __init__(self, max_bytes: int = ARENA_DEFAULT_BYTES):
        self.max_bytes = max(ARENA_MIN_BYTES, min(ARENA_MAX_BYTES, int(max_bytes)))
        self.entries: Dict[str, Dict[str, Any]] = {}
        self.seq = 0
        self.tx_generation_id = 0
        self.snapshots: Dict[str, Dict[str, Any]] = {}

    @staticmethod
    def _serialized_bytes(entries: Dict[str, Dict[str, Any]]) -> int:
        return len(json.dumps(entries, separators=(",", ":"), sort_keys=True).encode("utf-8"))

    def used_bytes(self) -> int:
        return self._serialized_bytes(self.entries)

    def _check_injection(self, key: str, value: str) -> None:
        blob = f"{key}\n{value}".lower()
        if any(pat in blob for pat in _ARENA_INJECTION_PATTERNS):
            raise ValueError("Prompt-injection pattern blocked in L2 arena")

    def put(self, key: str, value: str, trust_tier: int = TRUST_TOOL) -> Dict[str, Any]:
        k = str(key).strip()
        if not k:
            raise ValueError("L2 arena key must be non-empty")
        v = str(value)
        if trust_tier not in TRUST_NAMES or trust_tier < TRUST_ASSISTANT:
            raise ValueError(f"Invalid L2 trust_tier: {trust_tier}")
        self._check_injection(k, v)

        if k in self.entries:
            existing_tier = int(self.entries[k]["trust_tier"])
            if not trust_can_overwrite(trust_tier, existing_tier):
                raise PermissionError(
                    f"Trust violation: {TRUST_NAMES[trust_tier]} cannot overwrite "
                    f"{TRUST_NAMES.get(existing_tier, 'NONE')} key '{k}'"
                )

        staged = {ek: dict(ev) for ek, ev in self.entries.items()}
        next_seq = self.seq + 1
        staged[k] = {"value": v, "trust_tier": int(trust_tier), "seq": next_seq}

        evicted: List[str] = []
        while self._serialized_bytes(staged) > self.max_bytes:
            candidates = [
                (int(ev["trust_tier"]), int(ev["seq"]), ek)
                for ek, ev in staged.items()
                if ek != k and int(ev["trust_tier"]) < TRUST_USER
            ]
            if not candidates:
                raise MemoryError("L2 arena byte budget exceeded (U-tier entries cannot be evicted)")
            candidates.sort()
            _, _, victim = candidates[0]
            staged.pop(victim)
            evicted.append(victim)

        self.entries = staged
        self.seq = next_seq
        self.tx_generation_id += 1
        return {
            "ok": True,
            "key": k,
            "trust_ring": TRUST_NAMES[trust_tier],
            "evicted": evicted,
            "used_bytes": self.used_bytes(),
            "max_bytes": self.max_bytes,
            "tx_generation_id": self.tx_generation_id,
        }

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        ent = self.entries.get(key)
        if ent is None:
            return None
        self.seq += 1
        ent["seq"] = self.seq
        tier = int(ent["trust_tier"])
        return {
            "key": key,
            "value": str(ent["value"]),
            "trust_tier": tier,
            "trust_ring": TRUST_NAMES.get(tier, "NONE"),
            "seq": int(ent["seq"]),
        }

    def delete(self, key: str, caller_tier: int = TRUST_USER) -> bool:
        ent = self.entries.get(key)
        if ent is None:
            return False
        existing_tier = int(ent["trust_tier"])
        if not trust_can_overwrite(caller_tier, existing_tier):
            raise PermissionError(
                f"Trust violation: {TRUST_NAMES.get(caller_tier, 'NONE')} cannot delete "
                f"{TRUST_NAMES.get(existing_tier, 'NONE')} key '{key}'"
            )
        self.entries.pop(key)
        self.tx_generation_id += 1
        return True

    def query(self, terms: List[str], max_hits: int = 4) -> List[Dict[str, Any]]:
        needles = [str(t).strip().lower() for t in terms if len(str(t).strip()) >= 2]
        if not needles:
            return []
        hits: List[Tuple[int, int, Dict[str, Any]]] = []
        for k, ent in self.entries.items():
            hay = f"{k}\n{ent['value']}".lower()
            if any(n in hay for n in needles):
                tier = int(ent["trust_tier"])
                hits.append(
                    (
                        -tier,
                        -int(ent["seq"]),
                        {
                            "key": k,
                            "value": str(ent["value"]),
                            "trust_tier": tier,
                            "trust_ring": TRUST_NAMES.get(tier, "NONE"),
                            "seq": int(ent["seq"]),
                        },
                    )
                )
        hits.sort(key=lambda item: (item[0], item[1]))
        return [item[2] for item in hits[:max_hits]]

    def list_entries(self) -> List[Dict[str, Any]]:
        rows = [
            {
                "key": k,
                "value": str(ent["value"]),
                "trust_tier": int(ent["trust_tier"]),
                "trust_ring": TRUST_NAMES.get(int(ent["trust_tier"]), "NONE"),
                "seq": int(ent["seq"]),
            }
            for k, ent in self.entries.items()
        ]
        rows.sort(key=lambda r: (-int(r["trust_tier"]), -int(r["seq"])))
        return rows

    def snapshot(self, snap_id: Optional[str] = None) -> str:
        sid = str(snap_id).strip() if snap_id else f"snap_{self.tx_generation_id}_{len(self.snapshots) + 1}"
        self.snapshots[sid] = {
            "entries": {k: dict(v) for k, v in self.entries.items()},
            "seq": self.seq,
            "tx_generation_id": self.tx_generation_id,
        }
        while len(self.snapshots) > _ARENA_MAX_SNAPSHOTS:
            oldest = next(iter(self.snapshots))
            self.snapshots.pop(oldest)
        return sid

    def rollback(self, snap_id: Optional[str] = None) -> Dict[str, Any]:
        if not self.snapshots:
            raise KeyError("No L2 arena snapshots available")
        sid = str(snap_id).strip() if snap_id else list(self.snapshots.keys())[-1]
        if sid not in self.snapshots:
            raise KeyError(f"Unknown L2 arena snapshot: {sid}")
        snap = self.snapshots[sid]
        self.entries = {k: dict(v) for k, v in snap["entries"].items()}
        self.seq = int(snap["seq"])
        self.tx_generation_id = int(snap["tx_generation_id"])
        return {"ok": True, "rolled_back_to": sid, **self.status()}

    def status(self) -> Dict[str, Any]:
        counts = {"U": 0, "T": 0, "A": 0}
        for ent in self.entries.values():
            ring = TRUST_NAMES.get(int(ent["trust_tier"]), "NONE")
            if ring in counts:
                counts[ring] += 1
        return {
            "used_bytes": self.used_bytes(),
            "max_bytes": self.max_bytes,
            "entry_count": len(self.entries),
            "counts_by_ring": counts,
            "tx_generation_id": self.tx_generation_id,
            "snapshot_ids": list(self.snapshots.keys()),
        }

    def save(self, path: Path) -> str:
        payload = {
            "max_bytes": self.max_bytes,
            "seq": self.seq,
            "tx_generation_id": self.tx_generation_id,
            "entries": self.entries,
            "snapshots": self.snapshots,
        }
        canonical = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        crc = f"0x{zlib.crc32(canonical) & 0xFFFFFFFF:08x}"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps({"crc32": crc, "payload": payload}, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, path)
        return crc

    @classmethod
    def load(cls, path: Path, max_bytes: int = ARENA_DEFAULT_BYTES) -> "SessionMemoryArena":
        if not path.is_file():
            return cls(max_bytes=max_bytes)
        wrapper = json.loads(path.read_text(encoding="utf-8"))
        expected_crc = str(wrapper.get("crc32", ""))
        payload = wrapper.get("payload", {})
        canonical = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        actual_crc = f"0x{zlib.crc32(canonical) & 0xFFFFFFFF:08x}"
        if actual_crc != expected_crc:
            raise ValueError(f"L2 SessionMemoryArena CRC32 mismatch: {actual_crc} != {expected_crc}")
        arena = cls(max_bytes=int(payload.get("max_bytes", max_bytes)))
        arena.seq = int(payload.get("seq", 0))
        arena.tx_generation_id = int(payload.get("tx_generation_id", 0))
        arena.entries = {str(k): dict(v) for k, v in payload.get("entries", {}).items()}
        arena.snapshots = {str(k): dict(v) for k, v in payload.get("snapshots", {}).items()}
        return arena


@dataclass
class CogFrame192:
    """Exact 192-byte split-ring telemetry & contract frame (3 x 64 B cache lines)."""

    # 0x00..0x3F (64 B): Ring-0 scope & dependency registers
    step_counter: int = 0
    file_id: int = 0
    line_id: int = 0
    brace_depth: int = 0
    paren_depth: int = 0
    access_mode: int = ACCESS_NONE
    guard_bitmask: int = 0
    guard_stack_depth: int = 0
    active_scope_hash: int = 0
    inbound_code_refs: int = 0
    opaque_asset_refs: int = 0
    contract_violation_mask: int = 0

    # 0x90..0x9B (12 B): Trap & retry counters
    patch_no_op_count: int = 0
    oracle_retry_count: int = 0
    trap_mask: int = 0

    # 0x9C..0xBF (36 B): Provenance & PVS header
    pvs_mask_u64: int = 0
    oracle_epoch_crc: int = 0
    tx_generation_id: int = 0
    trust_tier: int = 0
    winning_pack_layer: int = 0
    blast_radius_hop: int = 0
    fired_rule_id: int = 0

    # 0x40..0x8F (80 B): Ring-3 isolated 4 x 20 B per-cartridge scratch banks
    _skill_banks: List[bytearray] = field(default_factory=lambda: [bytearray(20) for _ in range(4)])

    def __post_init__(self) -> None:
        if len(self._skill_banks) != 4 or any(len(b) != 20 for b in self._skill_banks):
            raise ValueError("CogFrame192 requires exactly 4 x 20-byte Ring-3 skill banks")

    @classmethod
    def from_v1_register_file(
        cls,
        reg: SplitRingRegisterFile,
        *,
        inbound_code_refs: int = 0,
        opaque_asset_refs: int = 0,
        contract_violation_mask: int = 0,
        pvs_mask_u64: int = 0,
        oracle_epoch_crc: int = 0,
        tx_generation_id: int = 0,
        trust_tier: int = 0,
        winning_pack_layer: int = 0,
        blast_radius_hop: int = 0,
        fired_rule_id: int = 0,
    ) -> "CogFrame192":
        frame = cls(
            step_counter=reg.step_counter,
            file_id=reg.file_id,
            line_id=reg.line_id,
            brace_depth=reg.brace_depth,
            paren_depth=reg.paren_depth,
            access_mode=reg.access_mode,
            guard_bitmask=reg.guard_bitmask,
            guard_stack_depth=reg.guard_stack_depth,
            active_scope_hash=reg.active_scope_hash,
            inbound_code_refs=inbound_code_refs,
            opaque_asset_refs=opaque_asset_refs,
            contract_violation_mask=contract_violation_mask,
            pvs_mask_u64=pvs_mask_u64,
            oracle_epoch_crc=oracle_epoch_crc,
            tx_generation_id=tx_generation_id,
            trust_tier=trust_tier,
            winning_pack_layer=winning_pack_layer,
            blast_radius_hop=blast_radius_hop,
            fired_rule_id=fired_rule_id,
        )
        for i in range(4):
            frame._skill_banks[i][:] = reg.read_skill_scratch(i)
        return frame

    def write_skill_scratch(self, slot_idx: int, offset: int, data: bytes) -> None:
        """Ring-3 isolated write: slot i cannot clobber slot j, Ring-0, or Provenance."""
        if not (0 <= slot_idx < 4):
            raise PermissionError(f"Invalid skill bank slot {slot_idx}")
        if offset < 0 or offset + len(data) > 20:
            raise PermissionError("Skill scratch write exceeds 20-byte isolated bank")
        self._skill_banks[slot_idx][offset : offset + len(data)] = data

    def read_skill_scratch(self, slot_idx: int) -> bytes:
        if not (0 <= slot_idx < 4):
            raise PermissionError(f"Invalid skill bank slot {slot_idx}")
        return bytes(self._skill_banks[slot_idx])

    def pack_192b(self) -> bytes:
        ring0 = struct.pack(
            RING0_FMT,
            self.step_counter & 0xFFFFFFFF,
            self.file_id & 0xFFFFFFFF,
            self.line_id & 0xFFFFFFFF,
            max(0, self.brace_depth) & 0xFFFFFFFF,
            max(0, self.paren_depth) & 0xFFFFFFFF,
            self.access_mode & 0xFFFFFFFF,
            self.guard_bitmask & 0xFFFFFFFF,
            self.guard_stack_depth & 0xFFFFFFFF,
            self.active_scope_hash & 0xFFFFFFFF,
            self.inbound_code_refs & 0xFFFFFFFF,
            self.opaque_asset_refs & 0xFFFFFFFF,
            self.contract_violation_mask & 0xFFFFFFFF,
            b"\x00" * 16,
        )
        assert len(ring0) == 64
        ring3 = b"".join(bytes(b) for b in self._skill_banks)
        assert len(ring3) == 80
        traps = struct.pack(
            TRAP_FMT,
            self.patch_no_op_count & 0xFFFFFFFF,
            self.oracle_retry_count & 0xFFFFFFFF,
            self.trap_mask & 0xFFFFFFFF,
        )
        assert len(traps) == 12
        prov_no_crc = struct.pack(
            "<QIIHHIQ",
            self.pvs_mask_u64 & 0xFFFFFFFFFFFFFFFF,
            self.oracle_epoch_crc & 0xFFFFFFFF,
            self.tx_generation_id & 0xFFFFFFFF,
            self.trust_tier & 0xFFFF,
            self.winning_pack_layer & 0xFFFF,
            self.blast_radius_hop & 0xFFFFFFFF,
            self.fired_rule_id & 0xFFFFFFFFFFFFFFFF,
        )
        body = ring0 + ring3 + traps + prov_no_crc
        assert len(body) == 188
        crc = zlib.crc32(body) & 0xFFFFFFFF
        raw = body + struct.pack("<I", crc)
        assert len(raw) == 192
        return raw

    @classmethod
    def unpack_192b(cls, raw: bytes) -> "CogFrame192":
        if len(raw) != 192:
            raise ValueError(f"Expected 192 bytes, got {len(raw)}")
        expected_crc = struct.unpack("<I", raw[188:192])[0]
        actual_crc = zlib.crc32(raw[:188]) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            raise ValueError(f"CogFrame192 CRC32 mismatch: {actual_crc:#x} != {expected_crc:#x}")

        r0 = struct.unpack(RING0_FMT, raw[0:64])
        banks = [bytearray(raw[64 + i * 20 : 64 + (i + 1) * 20]) for i in range(4)]
        tr = struct.unpack(TRAP_FMT, raw[144:156])
        pv = struct.unpack(PROV_FMT, raw[156:192])

        return cls(
            step_counter=r0[0],
            file_id=r0[1],
            line_id=r0[2],
            brace_depth=r0[3],
            paren_depth=r0[4],
            access_mode=r0[5],
            guard_bitmask=r0[6],
            guard_stack_depth=r0[7],
            active_scope_hash=r0[8],
            inbound_code_refs=r0[9],
            opaque_asset_refs=r0[10],
            contract_violation_mask=r0[11],
            patch_no_op_count=tr[0],
            oracle_retry_count=tr[1],
            trap_mask=tr[2],
            pvs_mask_u64=pv[0],
            oracle_epoch_crc=pv[1],
            tx_generation_id=pv[2],
            trust_tier=pv[3],
            winning_pack_layer=pv[4],
            blast_radius_hop=pv[5],
            fired_rule_id=pv[6],
            _skill_banks=banks,
        )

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
            "frame_bytes": 192,
            "step_counter": self.step_counter,
            "file_id": self.file_id,
            "line_id": self.line_id,
            "brace_depth": self.brace_depth,
            "paren_depth": self.paren_depth,
            "access_mode": ACCESS_NAMES.get(self.access_mode, "none"),
            "active_guards": active_guards,
            "editoronly_data_scope": (
                "ALREADY_INSIDE_WITH_EDITORONLY_DATA"
                if (self.guard_bitmask & GUARD_WITH_EDITORONLY_DATA)
                else "UNGUARDED_SHIPPING_RUNTIME"
            ),
            "editor_scope": (
                "ALREADY_INSIDE_WITH_EDITOR"
                if (self.guard_bitmask & GUARD_WITH_EDITOR)
                else "RUNTIME_NON_EDITOR"
            ),
            "active_scope_hash": f"0x{self.active_scope_hash & 0xFFFFFFFF:08x}",
            "inbound_code_refs": self.inbound_code_refs,
            "opaque_asset_refs": self.opaque_asset_refs,
            "opaque_asset_impact": (
                "OPAQUE_ASSETS_AFFECTED" if self.opaque_asset_refs > 0 else "NO_OPAQUE_ASSETS"
            ),
            "redirect_contract_status": (
                "REDIRECT_REQUIRED"
                if (self.contract_violation_mask & CONTRACT_VIOLATION_REDIRECT_REQUIRED)
                else "CONTRACT_SATISFIED"
            ),
            "contract_violation_mask": self.contract_violation_mask,
            "patch_no_op_count": self.patch_no_op_count,
            "oracle_retry_count": self.oracle_retry_count,
            "trap_mask": self.trap_mask,
            "pvs_mask_u64": f"0x{self.pvs_mask_u64 & 0xFFFFFFFFFFFFFFFF:016x}",
            "oracle_epoch_crc": f"0x{self.oracle_epoch_crc & 0xFFFFFFFF:08x}",
            "tx_generation_id": self.tx_generation_id,
            "trust_tier": self.trust_tier,
            "trust_ring": TRUST_NAMES.get(self.trust_tier, "NONE"),
            "winning_pack_layer": self.winning_pack_layer,
            "blast_radius_hop": self.blast_radius_hop,
            "fired_rule_id": f"0x{self.fired_rule_id & 0xFFFFFFFFFFFFFFFF:016x}",
        }
