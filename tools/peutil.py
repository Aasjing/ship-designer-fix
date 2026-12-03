"""独立用的 PE / 反汇编小工具（从 gamesetup_ext/tools/find_ui_inject.py 抽出来，只留必要部分）。

ship_designer_fix 的 tools/adapt.py 只依赖这个文件 + capstone，不依赖工作区里别的项目。
"""
import struct

import capstone


def load(path):
    with open(path, "rb") as f:
        data = f.read()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        raise SystemExit("not a PE file")
    timestamp = struct.unpack_from("<I", data, pe + 8)[0]
    nsect = struct.unpack_from("<H", data, pe + 6)[0]
    optsize = struct.unpack_from("<H", data, pe + 20)[0]
    opt = pe + 24
    magic = struct.unpack_from("<H", data, opt)[0]
    if magic != 0x20B:
        raise SystemExit("only PE32+ supported")
    base = struct.unpack_from("<Q", data, opt + 24)[0]
    dirs = opt + 112
    ndirs = struct.unpack_from("<I", data, opt + 108)[0]
    pdata_rva, pdata_size = struct.unpack_from("<II", data, dirs + 3 * 8) if ndirs > 3 else (0, 0)
    sections = []
    sec = opt + optsize
    for i in range(nsect):
        s = sec + i * 40
        name = data[s:s + 8].rstrip(b"\0").decode("ascii", "replace")
        vsize, va, rsize, rptr = struct.unpack_from("<IIII", data, s + 8)
        chars = struct.unpack_from("<I", data, s + 36)[0]
        sections.append({"name": name, "va": va, "vsize": vsize, "rsize": rsize,
                         "rptr": rptr, "exec": bool(chars & 0x20000000)})
    return data, base, timestamp, sections, pdata_rva, pdata_size


def va_to_off(sections, base, va):
    rva = va - base
    for s in sections:
        if s["va"] <= rva < s["va"] + max(s["vsize"], s["rsize"]):
            return s["rptr"] + (rva - s["va"])
    return None


def off_to_va(sections, base, off):
    for s in sections:
        if s["rptr"] <= off < s["rptr"] + s["rsize"]:
            return base + s["va"] + (off - s["rptr"])
    return None


def rva_to_off(sections, rva):
    for s in sections:
        if s["va"] <= rva < s["va"] + max(s["vsize"], s["rsize"]):
            return s["rptr"] + (rva - s["va"])
    return None


def find_string_va(data, sections, base, needle):
    start = 0
    while True:
        i = data.find(needle, start)
        if i < 0:
            return None
        va = off_to_va(sections, base, i)
        start = i + 1
        if va is not None:
            return va


class Pdata:
    def __init__(self, data, sections, pdata_rva, pdata_size):
        off = rva_to_off(sections, pdata_rva)
        self.entries = []
        for i in range(pdata_size // 12):
            begin, end, _unwind = struct.unpack_from("<III", data, off + i * 12)
            if begin:
                self.entries.append((begin, end))
        self.entries.sort()

    def function(self, rva):
        lo, hi = 0, len(self.entries) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            begin, end = self.entries[mid]
            if rva < begin:
                hi = mid - 1
            elif rva >= end:
                lo = mid + 1
            else:
                return begin, end
        return None, None


def scan_rip_refs(data, sections, base, targets):
    """字节扫描：RIP 相对寻址的三种形态，命中 targets 的记下来。

    只认 REX.W 的 lea/mov 是不够的：4.6 里 `CString(char const*)` 被内联成
    `movups xmm0, [rip+字面量]`，必须把 0F 前缀的 SSE 形态一起收。
    """
    hits = {}
    for s in sections:
        if not s["exec"]:
            continue
        p = s["rptr"]
        end = p + s["rsize"] - 7
        i = p
        while i <= end:
            if (data[i + 2] & 0xC7) == 0x05:
                disp = struct.unpack_from("<i", data, i + 3)[0]
                insn_va = base + s["va"] + (i - p)
                tgt = insn_va + 7 + disp
                if tgt in targets:
                    hits.setdefault(tgt, []).append(insn_va)
            i += 1
    return hits


def disasm_function(data, sections, base, start_rva, end_rva):
    off = rva_to_off(sections, start_rva)
    if off is None:
        return []
    size = end_rva - start_rva
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = True
    out = []
    for insn in md.disasm(data[off:off + size], base + start_rva):
        if insn.id == 0:
            continue
        rip_target = None
        imm_target = None
        for op in insn.operands:
            if op.type == capstone.x86.X86_OP_MEM and op.mem.base == capstone.x86.X86_REG_RIP:
                rip_target = insn.address + insn.size + op.mem.disp
            if op.type == capstone.x86.X86_OP_IMM and insn.mnemonic in ("call", "jmp"):
                imm_target = op.imm
        out.append({"rva": insn.address - base, "mnem": insn.mnemonic, "op": insn.op_str,
                    "rip": rip_target, "imm": imm_target})
    return out


def scan_call_sites(data, sections, base, target_rva):
    """字节扫描 E8 rel32，找出所有直接 call 到 target_rva 的位置。"""
    sites = []
    for s in sections:
        if not s["exec"]:
            continue
        p = s["rptr"]
        end = p + s["rsize"] - 5
        i = p
        while i <= end:
            if data[i] == 0xE8:
                rel = struct.unpack_from("<i", data, i + 1)[0]
                insn_va = base + s["va"] + (i - p)
                if insn_va + 5 + rel == base + target_rva:
                    sites.append(insn_va - base)
            i += 1
    return sites
