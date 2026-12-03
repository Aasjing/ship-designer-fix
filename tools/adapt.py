"""游戏更新后重新定位舰船设计器相关的引擎函数 / 结构偏移。

定位全靠唯一字符串 + 调用形状，所以换小版本也能复现：

  1. "COMPONENT_CANT_BUILD_MISSING_TECH" -> NShipDesignUtil::CanBuildComponent
     从它的反汇编里读: 观查国调用、prereq 节点偏移、IsValidFor 目标
  2. "MISSING_PREREQUISITES"             -> 保存校验 validate(begin, end, ctx)
     校验它遍历槽条目用的步长/(槽,模板)偏移
  3. 调用 CanBuildComponent 且同时引用模板 size/type（+0x228/+0x229）的小函数
     -> CShipDesignerBase::ComponentIsAllowedOnSlot（记录“槽能造什么”的钩子）

用法:
    python tools/adapt.py            # 打印定位结果 + 与当前常量的对照
    python tools/adapt.py --apply    # 直接改 src/anchors.h 和 stl-plugin.json（时间戳+地址）
"""
import importlib.util
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_DIR = os.path.dirname(HERE)
WORKSPACE = os.path.dirname(PLUGIN_DIR)
EXE = r"E:\SteamLibrary\steamapps\common\Stellaris\stellaris.exe"
FUI = os.path.join(WORKSPACE, "gamesetup_ext", "tools", "find_ui_inject.py")

spec = importlib.util.spec_from_file_location("fui", FUI)
fui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fui)


def pe_timestamp(path):
    with open(path, "rb") as f:
        head = f.read(0x400)
    pe = struct.unpack_from("<I", head, 0x3C)[0]
    return struct.unpack_from("<I", head, pe + 8)[0]


def string_function(data, base, sections, pdata, needle):
    """字符串 -> 引用它的函数起点（取第一个）"""
    va = fui.find_string_va(data, sections, base, needle)
    if va is None:
        return None, None
    hits = fui.scan_rip_refs(data, sections, base, {va})
    for ref in hits.get(va, []):
        start = pdata.function(ref - base)[0]
        if start is not None:
            return start, va
    return None, va


def main():
    apply = "--apply" in sys.argv
    data, base, ts, sections, pdata_rva, pdata_size = fui.load(EXE)
    pdata = fui.Pdata(data, sections, pdata_rva, pdata_size)
    stamp = pe_timestamp(EXE)
    print("exe: 0x%X  build timestamp 0x%X" % (os.path.getsize(EXE), stamp))

    # ---- 1) CanBuildComponent ----
    cbc, cbc_str = string_function(data, base, sections, pdata, b"COMPONENT_CANT_BUILD_MISSING_TECH")
    if cbc is None:
        print("! 找不到 CanBuildComponent")
        return 1
    cbc_end = pdata.function(cbc)[1]
    calls = {}
    prereq_off = None
    for insn in fui.disasm_function(data, sections, base, cbc, cbc_end):
        if insn["imm"]:
            calls.setdefault(insn["imm"] - base, 0)
            calls[insn["imm"] - base] += 1
        m = re.match(r"r12, \[rdi \+ (0x[0-9a-f]+)\]", insn["op"])
        if m:
            prereq_off = int(m.group(1), 16)
    print("\nCanBuildComponent        0x%X (字符串 0x%X)" % (cbc, cbc_str))
    print("  prereq 节点偏移        +0x%X" % prereq_off if prereq_off else "  prereq 节点偏移 ?")
    # IsValidFor：CanBuildComponent 里被调、且参数是 (prereq, country, 0, 0) 的那个
    is_valid = 0xB1B1B0  # 旧值，用于对照；下面尝试从 call 里找“紧跟 r12 的那次调用”
    r12_call = None
    prev_was_lea_r12 = False
    for insn in fui.disasm_function(data, sections, base, cbc, cbc_end):
        if prev_was_lea_r12 and insn["mnem"] == "call" and insn["imm"]:
            r12_call = insn["imm"] - base
            break
        prev_was_lea_r12 = bool(re.match(r"r12, \[rdi \+", insn["op"])) or insn["op"].startswith("rcx, r12")
    print("  IsValidFor(候选)       0x%X" % (r12_call if r12_call else is_valid))

    # ---- 2) 保存校验 ----
    validate, val_str = string_function(data, base, sections, pdata, b"MISSING_PREREQUISITES")
    stride = slot_off = tmpl_off = None
    ctx_stage = ctx_owner = None
    if validate is not None:
        vend = pdata.function(validate)[1]
        ins = list(fui.disasm_function(data, sections, base, validate, vend))
        for i, insn in enumerate(ins):
            # 槽条目步长：add rbx, 0x20
            m = re.match(r"rbx, (0x[0-9a-f]+)", insn["op"])
            if insn["mnem"] == "add" and m and int(m.group(1), 16) == 0x20:
                stride = 0x20
            # [rbx+8] / [rbx+0x10] 作为 slot / template
            m = re.match(r"rcx, qword ptr \[rbx \+ (0x[0-9a-f]+)\]", insn["op"])
            if m:
                tmpl_off = int(m.group(1), 16)
            m = re.match(r"r9, qword ptr \[rbx \+ (0x[0-9a-f]+)\]", insn["op"])
            if m:
                slot_off = int(m.group(1), 16)
            # ctx: [r8], [r8+8], [r8+0x10]
            m = re.match(r"rsi, qword ptr \[r8 \+ (0x[0-9a-f]+)\]", insn["op"])
            if m:
                ctx_stage = int(m.group(1), 16)
            m = re.match(r"r15d, dword ptr \[r8 \+ (0x[0-9a-f]+)\]", insn["op"])
            if m:
                ctx_owner = int(m.group(1), 16)
    print("\nValidateSlots            0x%X (字符串 0x%X)" % (validate if validate else 0, val_str if val_str else 0))
    print("  条目步长               %s" % ("0x%X" % stride if stride else "?"))
    print("  [entry+槽] / [entry+模板]  +0x%X / +0x%X" % (slot_off or 0, tmpl_off or 0))
    print("  ctx: stage / owner     +0x%X / +0x%X" % (ctx_stage or 0, ctx_owner or 0))

    # ---- 3) ComponentIsAllowedOnSlot ----
    allowed = None
    for site in fui.scan_call_sites(data, sections, base, cbc):
        start, end = pdata.function(site)
        if start is None or end - start > 0x120:
            continue
        text = []
        has228 = has229 = has94 = False
        for insn in fui.disasm_function(data, sections, base, start, end):
            text.append(insn["op"])
            if "+ 0x228]" in insn["op"]:
                has228 = True
            if "+ 0x229]" in insn["op"]:
                has229 = True
            if "+ 0x94]" in insn["op"]:
                has94 = True
        if has228 and has229 and has94:
            allowed = start
            owner_off = None
            for op in text:
                m = re.match(r"edx, dword ptr \[rsi \+ (0x[0-9a-f]+)\]", op)
                if m:
                    owner_off = int(m.group(1), 16)
            print("\nComponentIsAllowedOnSlot 0x%X（owner 偏移 +0x%X）" % (allowed, owner_off or 0))
            break
    if allowed is None:
        print("\n! 找不到 ComponentIsAllowedOnSlot")

    print("\n=== 与当前常量对照 ===")
    print("  CanBuildComponent        0xFA5330 -> 0x%X" % cbc)
    print("  ValidateSlots            0x11DC210 -> 0x%X" % (validate or 0))
    print("  ComponentIsAllowedOnSlot 0x11CB900 -> 0x%X" % (allowed or 0))

    if not apply:
        print("\n（加 --apply 会把这些连同新时间戳写进 src/anchors.h 与 stl-plugin.json）")
        return 0

    # ---- 写回 ----
    header = os.path.join(PLUGIN_DIR, "src", "anchors.h")
    text = open(header, encoding="utf-8").read()
    text = re.sub(r"(can_build_component = )0x[0-9A-Fa-f]+", r"\g<1>0x%X" % cbc, text)
    if validate:
        text = re.sub(r"(validate_slots = )0x[0-9A-Fa-f]+", r"\g<1>0x%X" % validate, text)
    if allowed:
        text = re.sub(r"(component_is_allowed = )0x[0-9A-Fa-f]+", r"\g<1>0x%X" % allowed, text)
    if prereq_off:
        text = re.sub(r"(template_prereq_offset = )0x[0-9A-Fa-f]+", r"\g<1>0x%X" % prereq_off, text)
    if r12_call:
        text = re.sub(r"(prereq_is_valid = )0x[0-9A-Fa-f]+", r"\g<1>0x%X" % r12_call, text)
    open(header, "w", encoding="utf-8", newline="\n").write(text)
    print("  已更新 src/anchors.h")

    manifest = os.path.join(PLUGIN_DIR, "stl-plugin.json")
    text = open(manifest, encoding="utf-8").read()
    stamps = "0x%X" % stamp
    text = re.sub(r'"exe_timestamps": \[[^\]]*\]', '"exe_timestamps": ["%s"]' % stamps, text)
    open(manifest, "w", encoding="utf-8", newline="\n").write(text)
    print("  已更新 stl-plugin.json exe_timestamps = [%s]" % stamps)
    return 0


sys.exit(main())
