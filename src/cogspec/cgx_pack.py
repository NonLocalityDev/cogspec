"""16 KiB page-aligned CGXPACK1 compiler, zero-copy mmap + direct_io loader, and i128 parabolic scope hull."""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import hashlib
import json
import mmap
import os
import struct
import sys
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

PAGE_ALIGN = 16384  # 16 KiB (x86-64 4K + ARM64/Apple Silicon 16K zero-copy VM page boundary)
MAGIC_V1 = b"CGXPACK1"
MAGIC_V2 = b"CGXPACK2"
MAGIC = MAGIC_V1
HEADER_FMT = "<8sHHIQ32s8s"  # 64 bytes exact
LUMP_FMT = "<12sQQI"       # 32 bytes exact per lump directory entry
T_MAX = 1 << 24              # Max monotonic session ticks for exact fixed-point parabolic hull
DIRECT_IO_ELIGIBLE = 0x1


def align_up(offset: int, alignment: int = PAGE_ALIGN) -> int:
    return (offset + alignment - 1) & ~(alignment - 1)


def parabolic_hull_score(query_key: int, cand_key: int, step_t: int) -> int:
    """Exact arbitrary-precision integer (i128-safe) 2D parabolic upper-hull score.

    Lifts 1D scope ID k onto (2k, -k^2) with monotonic step perturbation t in [0, T_MAX).
    Guarantees strict unique maximum at cand_key == query_key with latest-write tie-breaking
    and zero IEEE-754 mantissa aliasing.
    """
    if not (0 <= query_key < (1 << 30) and 0 <= cand_key < (1 << 30)):
        raise ValueError("Scope key out of 30-bit bound")
    if not (0 <= step_t < T_MAX):
        raise ValueError("Step tick out of 24-bit bound")
    return ((2 * query_key * cand_key) - (cand_key * cand_key)) * T_MAX + step_t


@dataclass(frozen=True)
class ParabolicScopeKV:
    """Mutable symbolic scope sidecar using exact integer parabolic hull queries."""
    entries: List[Tuple[int, int, str]]  # (scope_key, step_t, value)

    def write(self, scope_key: int, step_t: int, value: str) -> "ParabolicScopeKV":
        return ParabolicScopeKV(self.entries + [(scope_key, step_t, value)])

    def read_latest(self, query_key: int) -> Optional[str]:
        if not self.entries:
            return None
        best_score = None
        best_key = None
        best_val = None
        for k, t, val in self.entries:
            s = parabolic_hull_score(query_key, k, t)
            if best_score is None or s > best_score:
                best_score = s
                best_key = k
                best_val = val
        return best_val if best_key == query_key else None


class _DirectIOReader:
    """Unbuffered 16 KiB-aligned disk reader (Windows FILE_FLAG_NO_BUFFERING / POSIX O_DIRECT)."""

    def __init__(self, path: Path, file_size: int):
        self.path = path
        self.file_size = file_size
        self.reads = 0
        self.bytes_read = 0
        self._closed = False
        self._buf_ptr: Optional[int] = None
        self._buf_size = 0
        self._handle: Optional[int] = None
        self._fd: Optional[int] = None
        self._use_o_direct = False
        self._path_str = str(path)

        if sys.platform == "win32":
            k32 = ctypes.windll.kernel32
            k32.CreateFileW.argtypes = [
                ctypes.wintypes.LPCWSTR,
                ctypes.wintypes.DWORD,
                ctypes.wintypes.DWORD,
                ctypes.c_void_p,
                ctypes.wintypes.DWORD,
                ctypes.wintypes.DWORD,
                ctypes.c_void_p,
            ]
            k32.CreateFileW.restype = ctypes.c_void_p
            k32.VirtualAlloc.argtypes = [
                ctypes.c_void_p,
                ctypes.c_size_t,
                ctypes.wintypes.DWORD,
                ctypes.wintypes.DWORD,
            ]
            k32.VirtualAlloc.restype = ctypes.c_void_p
            k32.VirtualFree.argtypes = [
                ctypes.c_void_p,
                ctypes.c_size_t,
                ctypes.wintypes.DWORD,
            ]
            k32.VirtualFree.restype = ctypes.wintypes.BOOL
            k32.SetFilePointerEx.argtypes = [
                ctypes.c_void_p,
                ctypes.c_int64,
                ctypes.POINTER(ctypes.c_int64),
                ctypes.wintypes.DWORD,
            ]
            k32.SetFilePointerEx.restype = ctypes.wintypes.BOOL
            k32.ReadFile.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.wintypes.DWORD,
                ctypes.POINTER(ctypes.wintypes.DWORD),
                ctypes.c_void_p,
            ]
            k32.ReadFile.restype = ctypes.wintypes.BOOL
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            k32.CloseHandle.restype = ctypes.wintypes.BOOL
            self._k32 = k32

            GENERIC_READ = 0x80000000
            FILE_SHARE_READ = 0x00000001
            OPEN_EXISTING = 3
            FILE_FLAG_NO_BUFFERING = 0x20000000
            FILE_FLAG_RANDOM_ACCESS = 0x10000000
            INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

            handle = k32.CreateFileW(
                str(path),
                GENERIC_READ,
                FILE_SHARE_READ,
                None,
                OPEN_EXISTING,
                FILE_FLAG_NO_BUFFERING | FILE_FLAG_RANDOM_ACCESS,
                None,
            )
            if not handle or handle == INVALID_HANDLE_VALUE:
                err = ctypes.get_last_error()
                raise OSError(err, f"CreateFileW(NO_BUFFERING) failed for {path}")
            self._handle = handle
            self._ensure_buf(65536)
        else:
            o_direct = getattr(os, "O_DIRECT", 0)
            if o_direct and hasattr(os, "preadv"):
                try:
                    self._fd = os.open(self._path_str, os.O_RDONLY | o_direct)
                    self._use_o_direct = True
                except OSError:
                    self._fd = os.open(self._path_str, os.O_RDONLY)
            else:
                self._fd = os.open(self._path_str, os.O_RDONLY)

    def _ensure_buf(self, size: int) -> None:
        if size <= self._buf_size and self._buf_ptr is not None:
            return
        if self._buf_ptr is not None:
            self._k32.VirtualFree(ctypes.c_void_p(self._buf_ptr), 0, 0x8000)
            self._buf_ptr = None
        ptr = self._k32.VirtualAlloc(None, size, 0x3000, 0x04)
        if not ptr:
            raise MemoryError(f"VirtualAlloc({size}) failed")
        self._buf_ptr = ptr
        self._buf_size = size

    def read_exact(self, abs_off: int, length: int) -> bytes:
        if length == 0:
            return b""
        if abs_off < 0 or abs_off + length > self.file_size:
            raise ValueError(f"direct_io read [{abs_off}, {abs_off + length}) out of bounds ({self.file_size})")

        aligned_start = (abs_off // PAGE_ALIGN) * PAGE_ALIGN
        delta = abs_off - aligned_start
        aligned_len = align_up(delta + length, PAGE_ALIGN)

        if sys.platform == "win32":
            self._ensure_buf(aligned_len)
            new_pos = ctypes.c_int64(0)
            if not self._k32.SetFilePointerEx(
                ctypes.c_void_p(self._handle), ctypes.c_int64(aligned_start), ctypes.byref(new_pos), 0
            ):
                raise OSError("SetFilePointerEx failed")
            got = ctypes.wintypes.DWORD(0)
            if not self._k32.ReadFile(
                ctypes.c_void_p(self._handle),
                ctypes.c_void_p(self._buf_ptr),
                aligned_len,
                ctypes.byref(got),
                None,
            ):
                raise OSError(f"ReadFile(NO_BUFFERING, off={aligned_start}, len={aligned_len}) failed")
            raw = ctypes.string_at(self._buf_ptr, got.value)
            self.reads += 1
            self.bytes_read += int(got.value)
            return raw[delta : delta + length]

        assert self._fd is not None
        if self._use_o_direct:
            buf = mmap.mmap(-1, aligned_len)
            try:
                n = os.preadv(self._fd, [buf], aligned_start)
                raw = buf[:n]
            except OSError:
                os.close(self._fd)
                self._fd = os.open(self._path_str, os.O_RDONLY)
                self._use_o_direct = False
                raw = os.pread(self._fd, aligned_len, aligned_start)
            finally:
                buf.close()
        else:
            raw = os.pread(self._fd, aligned_len, aligned_start)
        self.reads += 1
        self.bytes_read += len(raw)
        return raw[delta : delta + length]

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if sys.platform == "win32":
            if self._buf_ptr is not None:
                self._k32.VirtualFree(ctypes.c_void_p(self._buf_ptr), 0, 0x8000)
                self._buf_ptr = None
            if self._handle is not None:
                self._k32.CloseHandle(ctypes.c_void_p(self._handle))
                self._handle = None
        elif self._fd is not None:
            os.close(self._fd)
            self._fd = None


def pack_cgx(
    source_dir: Path,
    out_pack: Path,
    version: int = 1,
    graph_csr_bytes: bytes = b"",
    lenses_bytes: bytes = b"",
) -> Dict[str, int]:
    """Compiles a human-editable .cgx folder into a 16 KiB-aligned CGXPACK1 or CGXPACK2 archive."""
    if version not in (1, 2):
        raise ValueError(f"Unsupported CGXPACK version: {version}")
    manifest_bytes = (source_dir / "manifest.json").read_bytes()
    entries_path = source_dir / "knowledge" / "entries.jsonl"
    entries_lines = (
        [ln.strip() for ln in entries_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if entries_path.exists()
        else []
    )

    # Build contiguous PAK_DATA and relative 32-bit offset index PAK_INDEX
    pak_data_chunks: List[bytes] = []
    symbol_index: Dict[str, List[int]] = {}
    cursor = 0
    for raw_line in entries_lines:
        rec = json.loads(raw_line)
        encoded = json.dumps(rec, separators=(",", ":")).encode("utf-8") + b"\n"
        pak_data_chunks.append(encoded)
        sym = rec["symbol"]
        symbol_index.setdefault(sym, [cursor, len(encoded)])
        for alias in rec.get("aliases", []):
            symbol_index.setdefault(alias, [cursor, len(encoded)])
        cursor += len(encoded)

    pak_data_bytes = b"".join(pak_data_chunks)
    pak_index_bytes = json.dumps(symbol_index, separators=(",", ":")).encode("utf-8")

    rules_path = source_dir / "behavior" / "rules.jsonl"
    rules_bytes = rules_path.read_bytes() if rules_path.exists() else b""
    oracle_path = source_dir / "verify" / "oracle.json"
    oracle_bytes = oracle_path.read_bytes() if oracle_path.exists() else b"{}"

    if version == 2:
        raw_lumps = [
            ("MANIFEST", manifest_bytes),
            ("PAK_INDEX", pak_index_bytes),
            ("PAK_DATA", pak_data_bytes),
            ("GRAPH_CSR", graph_csr_bytes or b"{}"),
            ("LENSES", lenses_bytes or b"{}"),
            ("RULES_WIT", rules_bytes),
            ("ORACLE", oracle_bytes),
        ]
        magic = MAGIC_V2
    else:
        raw_lumps = [
            ("MANIFEST", manifest_bytes),
            ("PAK_INDEX", pak_index_bytes),
            ("PAK_DATA", pak_data_bytes),
            ("RULES_WIT", rules_bytes),
            ("ORACLE", oracle_bytes),
        ]
        magic = MAGIC_V1

    dir_end = 64 + 32 * len(raw_lumps)
    curr_offset = align_up(dir_end, PAGE_ALIGN)

    lump_records = []
    hasher = hashlib.sha256()
    for name, payload in raw_lumps:
        crc = zlib.crc32(payload) & 0xFFFFFFFF
        lump_records.append((name, curr_offset, len(payload), crc, payload))
        hasher.update(payload)
        curr_offset = align_up(curr_offset + max(1, len(payload)), PAGE_ALIGN)

    total_size = curr_offset
    buf = bytearray(total_size)

    header = struct.pack(
        HEADER_FMT,
        magic,
        version,             # spec major/minor v1 or v2
        DIRECT_IO_ELIGIBLE,  # flags: 16 KiB aligned direct_io eligible
        len(lump_records),
        64,                  # directory offset
        hasher.digest(),
        b"\x00" * 8,
    )
    buf[0:64] = header

    for idx, (name, off, size, crc, payload) in enumerate(lump_records):
        entry_off = 64 + idx * 32
        buf[entry_off : entry_off + 32] = struct.pack(
            LUMP_FMT,
            name.encode("ascii")[:12].ljust(12, b"\x00"),
            off,
            size,
            crc,
        )
        buf[off : off + size] = payload

    out_pack.parent.mkdir(parents=True, exist_ok=True)
    out_pack.write_bytes(buf)
    return {name: off for name, off, _, _, _ in lump_records}


def pack_cgx_v2(
    source_dir: Path,
    out_pack: Path,
    graph_csr_bytes: bytes = b"",
    lenses_bytes: bytes = b"",
) -> Dict[str, int]:
    """Compiles a .cgx folder into a 16 KiB-aligned 7-lump CGXPACK2 archive."""
    return pack_cgx(
        source_dir,
        out_pack,
        version=2,
        graph_csr_bytes=graph_csr_bytes,
        lenses_bytes=lenses_bytes,
    )


class MountedPack:
    """Bounds-checked, crc32-verified CGXPACK1 reader supporting zero-copy mmap and 16 KiB direct_io."""

    def __init__(self, pack_path: Path, mount_mode: str = "mmap"):
        if mount_mode not in ("mmap", "direct_io"):
            raise ValueError(f"Unsupported mount_mode: {mount_mode!r}")
        self.path = pack_path
        self.mount_mode = mount_mode
        self.file_size = pack_path.stat().st_size
        self.flags = 0
        self.direct_io_eligible = False
        self.lumps: Dict[str, Tuple[int, int]] = {}
        self._pinned_lumps: Dict[str, bytes] = {}
        self._fh = None
        self._mm: Optional[mmap.mmap] = None
        self._dio: Optional[_DirectIOReader] = None

        if mount_mode == "mmap":
            self._fh = open(pack_path, "rb")
            self._mm = mmap.mmap(self._fh.fileno(), 0, access=mmap.ACCESS_READ)
        else:
            self._dio = _DirectIOReader(pack_path, self.file_size)

        self._verify_and_index()
        self.manifest = json.loads(self.read_lump("MANIFEST").decode("utf-8"))
        self._pak_index: Dict[str, Tuple[int, int]] = json.loads(
            self.read_lump("PAK_INDEX").decode("utf-8")
        )
        self._pak_data_off, self._pak_data_size = self.lumps["PAK_DATA"]

    @property
    def direct_io_reads(self) -> int:
        return self._dio.reads if self._dio is not None else 0

    @property
    def direct_io_bytes(self) -> int:
        return self._dio.bytes_read if self._dio is not None else 0

    def _verify_and_index(self) -> None:
        if self.file_size < 64:
            raise ValueError("Truncated CGXPACK1 header")
        if self._mm is not None:
            hdr_page = self._mm[0 : min(self.file_size, PAGE_ALIGN)]
        else:
            assert self._dio is not None
            hdr_page = self._dio.read_exact(0, min(self.file_size, PAGE_ALIGN))

        magic, ver, flags, count, dir_off, _sha, _res = struct.unpack(HEADER_FMT, hdr_page[0:64])
        if (magic, ver) not in ((MAGIC_V1, 1), (MAGIC_V2, 2)):
            raise ValueError(f"Invalid CGXPACK header: {magic!r} v{ver}")
        self.version = ver
        self.flags = flags
        self.direct_io_eligible = bool(flags & DIRECT_IO_ELIGIBLE)
        if dir_off + count * 32 > self.file_size:
            raise ValueError("Lump directory exceeds file bounds")

        prev_end = dir_off + count * 32
        for i in range(count):
            pos = dir_off + i * 32
            raw_name, off, size, expected_crc = struct.unpack(LUMP_FMT, hdr_page[pos : pos + 32])
            name = raw_name.rstrip(b"\x00").decode("ascii")
            if off % PAGE_ALIGN != 0:
                raise ValueError(f"Lump {name} offset {off:#x} violates 16 KiB page alignment")
            if off < prev_end or off + size > self.file_size:
                raise ValueError(f"Lump {name} out-of-bounds or overlapping partition")

            if self._mm is not None:
                actual_crc = zlib.crc32(self._mm[off : off + size]) & 0xFFFFFFFF
            else:
                assert self._dio is not None
                if name == "PAK_DATA":
                    # Stream PAK_DATA CRC32 in 64 KiB aligned chunks without pinning PAK_DATA in RAM
                    crc_acc = 0
                    rem = size
                    cur = off
                    while rem > 0:
                        take = min(rem, 65536)
                        crc_acc = zlib.crc32(self._dio.read_exact(cur, take), crc_acc)
                        cur += take
                        rem -= take
                    actual_crc = crc_acc & 0xFFFFFFFF
                else:
                    payload = self._dio.read_exact(off, size)
                    actual_crc = zlib.crc32(payload) & 0xFFFFFFFF
                    self._pinned_lumps[name] = payload

            if actual_crc != expected_crc:
                raise ValueError(f"CRC32 mismatch on lump {name}")
            self.lumps[name] = (off, size)
            prev_end = off + size

    def read_lump(self, name: str) -> bytes:
        off, size = self.lumps[name]
        if self._mm is not None:
            return self._mm[off : off + size]
        if name in self._pinned_lumps:
            return self._pinned_lumps[name]
        assert self._dio is not None
        return self._dio.read_exact(off, size)

    def lookup_symbol(self, symbol: str) -> Optional[dict]:
        span = self._pak_index.get(symbol)
        if span is None:
            return None
        rel_off, length = span
        if rel_off < 0 or length < 0 or rel_off + length > self._pak_data_size:
            raise ValueError("PAK_INDEX relative offset out of PAK_DATA bounds")
        abs_off = self._pak_data_off + rel_off
        if self._mm is not None:
            raw = self._mm[abs_off : abs_off + length]
        else:
            assert self._dio is not None
            raw = self._dio.read_exact(abs_off, length)
        return json.loads(raw.decode("utf-8"))

    def close(self) -> None:
        if self._mm is not None:
            self._mm.close()
            self._mm = None
        if self._fh is not None:
            self._fh.close()
            self._fh = None
        if self._dio is not None:
            self._dio.close()
            self._dio = None


class LoadoutMemoryBus:
    """Composes multiple 0-VRAM MountedPacks with Unreal-.pak-style reverse precedence."""

    def __init__(self, packs: List[MountedPack]):
        self.packs = packs  # Later mounts shadow earlier mounts

    def lookup(self, query_symbol: str) -> Optional[dict]:
        if "::" in query_symbol:
            ns, sym = query_symbol.split("::", 1)
            for p in self.packs:
                if p.manifest["id"] == ns:
                    return p.lookup_symbol(sym)
            return None
        for p in reversed(self.packs):
            hit = p.lookup_symbol(query_symbol)
            if hit is not None:
                return hit
        return None


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Usage: python3 -m cogspec.cgx_pack <source.cgx> <output.cgx.pack>")
        sys.exit(1)
    offsets = pack_cgx(Path(sys.argv[1]), Path(sys.argv[2]))
    print(json.dumps({"packed": sys.argv[2], "lump_offsets": offsets}, indent=2))
