"""游戏更新后重新定位舰船设计器相关的引擎函数 / 结构偏移。

定位全靠唯一字符串 + 调用形状，所以换小版本也能复现：

  1. "COMPONENT_CANT_BUILD_MISSING_TECH" -> NShipDesignUtil::CanBuildComponent
     从它的反汇编里读: 观查国调用、prereq 节点偏移、IsValidFor 目标，
     以及 GetLocalObserved / Template::IsAllowed / g_CurrentGameState
  2. "MISSING_PREREQUISITES"             -> 保存校验 validate(begin, end, ctx)
     校验它遍历槽条目用的步长/(槽,模板)偏移
  3. 调用 CanBuildComponent 且同时引用模板 size/type（+0x228/+0x229）的小函数
     -> CShipDesignerBase::ComponentIsAllowedOnSlot（记录“槽能造什么”的钩子）
  4. IsValidFor 后面、遍历同一子节点数组调虚表 +0x18 的小函数
     -> CTechnologyPrereqNodeAnd::CollectAllMissingTechs（只用于核对）

用法:
    python tools/adapt.py            # 打印定位结果 + 与当前常量的对照
    python tools/adapt.py --apply    # 直接改 src/anchors.h 和 stl-plugin.json（时间戳+地址）
"""
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_DIR = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import peutil as fui  # noqa: E402  （同目录的独立 PE 工具）

# exe 路径：--exe 参数 > 环境变量 STELLARIS_EXE > 常见 Steam 安装位置（哪个存在用哪个）
COMMON_EXE_PATHS = [
    r"C:\Program Files (x86)\Steam\steamapps\common\Stellaris\stellaris.exe",
    r"D:\SteamLibrary\steamapps\common\Stellaris\stellaris.exe",
    r"E:\SteamLibrary\steamapps\common\Stellaris\stellaris.exe",
    r"F:\SteamLibrary\steamapps\common\Stellaris\stellaris.exe",
]


def exe_path():
    for i, arg in enumerate(sys.argv):
        if arg == "--exe" and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
        if arg.startswith("--exe="):
            return arg.split("=", 1)[1]
    env = os.environ.get("STELLARIS_EXE")
    if env:
        return env
    for candidate in COMMON_EXE_PATHS:
        if os.path.exists(candidate):
            return candidate
    return COMMON_EXE_PATHS[0]


EXE = exe_path()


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


def find_collect_missing(pdata, data, sections, base, is_valid_rva):
    """CTechnologyPrereqNodeAnd::CollectAllMissingTechs。

    形状：紧跟在 IsValidFor 后面不远、遍历同一套子节点数组（+0x10 指针、+0x1c 个数），
    对每个孩子调虚表 +0x18（Windows 的槽位比 4.5 Linux 小 8：4.5 是 +0x20）。
    """
    for begin, end in pdata.entries:
        if begin <= is_valid_rva or begin - is_valid_rva > 0x1000:
            continue
        if end - begin > 0x100:
            continue
        ins = list(fui.disasm_function(data, sections, base, begin, end))
        ops = [i["op"] for i in ins]
        if not any("+ 0x1c]" in op for op in ops) or not any("+ 0x10]" in op for op in ops):
            continue
        if any(i["mnem"] == "call" and "+ 0x18]" in i["op"] for i in ins):
            return begin
    return None


def main():
    apply = "--apply" in sys.argv
    if not os.path.exists(EXE):
        print("找不到 stellaris.exe: %s" % EXE)
        print("用 --exe <路径> 或环境变量 STELLARIS_EXE 指定。")
        return 1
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
    call_order = []
    game_state_global = None
    for insn in fui.disasm_function(data, sections, base, cbc, cbc_end):
        if insn["imm"]:
            calls.setdefault(insn["imm"] - base, 0)
            calls[insn["imm"] - base] += 1
            if insn["mnem"] == "call":
                call_order.append(insn["imm"] - base)
        if game_state_global is None and insn["mnem"] == "mov" and re.match(r"r13, qword ptr \[rip", insn["op"]):
            game_state_global = insn["rip"] - base
        m = re.match(r"r12, \[rdi \+ (0x[0-9a-f]+)\]", insn["op"])
        if m:
            prereq_off = int(m.group(1), 16)
    # 序言里前两个直接调用：GetLocalObserved、CComponentTemplate::IsAllowed
    get_local_observed = call_order[0] if len(call_order) > 0 else None
    template_is_allowed = call_order[1] if len(call_order) > 1 else None
    print("\nCanBuildComponent        0x%X (字符串 0x%X)" % (cbc, cbc_str))
    print("  prereq 节点偏移        +0x%X" % prereq_off if prereq_off else "  prereq 节点偏移 ?")
    print("  GetLocalObserved       0x%X" % get_local_observed if get_local_observed else "  GetLocalObserved ?")
    print("  Template::IsAllowed    0x%X" % template_is_allowed if template_is_allowed else "  Template::IsAllowed ?")
    print("  g_CurrentGameState     0x%X" % game_state_global if game_state_global else "  g_CurrentGameState ?")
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
    collect_missing = find_collect_missing(pdata, data, sections, base, r12_call) if r12_call else None
    print("  CollectMissingTechs    0x%X" % collect_missing if collect_missing else "  CollectMissingTechs ?")

    # ---- 2) 保存校验 ----
    validate, val_str = string_function(data, base, sections, pdata, b"MISSING_PREREQUISITES")
    stride = slot_off = tmpl_off = None
    ctx_stage = ctx_owner = None
    if validate is not None:
        vend = pdata.function(validate)[1]
        ins = list(fui.disasm_function(data, sections, base, validate, vend))
        # 槽条目步长：循环末尾的 add rbx, N
        for insn in ins:
            m = re.match(r"rbx, (0x[0-9a-f]+)$", insn["op"])
            if insn["mnem"] == "add" and m:
                stride = int(m.group(1), 16)
                break
        # 槽/模板偏移：只看 call CanBuildComponent 之前那几条
        for i, insn in enumerate(ins):
            if insn["imm"] and (insn["imm"] - base) == cbc:
                for back in ins[max(0, i - 8):i]:
                    m = re.match(r"rcx, qword ptr \[(?:rbx)(?: \+ (0x[0-9a-f]+|\d+))?\]", back["op"])
                    if m:
                        tmpl_off = int(m.group(1), 0) if m.group(1) else 0
                    m = re.match(r"r9, qword ptr \[(?:rbx)(?: \+ (0x[0-9a-f]+|\d+))?\]", back["op"])
                    if m:
                        slot_off = int(m.group(1), 0) if m.group(1) else 0
                break
        # ctx：序言里从 [r8+…] 取的三样（stage / owner / reason）
        for insn in ins[:24]:
            m = re.match(r"r14, qword ptr \[(?:r8)(?: \+ (0x[0-9a-f]+|\d+))?\]", insn["op"])
            if m:
                ctx_stage = int(m.group(1), 0) if m.group(1) else 0
            m = re.match(r"r15d, dword ptr \[(?:r8)(?: \+ (0x[0-9a-f]+|\d+))?\]", insn["op"])
            if m:
                ctx_owner = int(m.group(1), 0) if m.group(1) else 0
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

    header_text = open(os.path.join(PLUGIN_DIR, "src", "anchors.h"), encoding="utf-8").read()

    def current(name):
        m = re.search(name + r" = (0x[0-9A-Fa-f]+)", header_text)
        return m.group(1) if m else "?"

    print("\n=== 与 src/anchors.h 当前常量对照 ===")
    print("  CanBuildComponent        %s -> 0x%X" % (current("can_build_component"), cbc))
    print("  ValidateSlots            %s -> 0x%X" % (current("validate_slots"), validate or 0))
    print("  ComponentIsAllowedOnSlot %s -> 0x%X" % (current("component_is_allowed"), allowed or 0))
    print("  GetLocalObserved         %s -> 0x%X" % (current("get_local_observed"), get_local_observed or 0))
    print("  Template::IsAllowed      %s -> 0x%X" % (current("template_is_allowed"), template_is_allowed or 0))
    print("  Prereq::IsValidFor       %s -> 0x%X" % (current("prereq_is_valid"), r12_call or 0))
    print("  CollectMissingTechs      %s -> 0x%X" % (current("collect_missing_techs"), collect_missing or 0))
    print("  g_CurrentGameState       %s -> 0x%X" % (current("game_state_global"), game_state_global or 0))
    if prereq_off:
        print("  template prereq offset   %s -> 0x%X" % (current("template_prereq_offset"), prereq_off))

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
    if get_local_observed:
        text = re.sub(r"(get_local_observed = )0x[0-9A-Fa-f]+", r"\g<1>0x%X" % get_local_observed, text)
    if template_is_allowed:
        text = re.sub(r"(template_is_allowed = )0x[0-9A-Fa-f]+", r"\g<1>0x%X" % template_is_allowed, text)
    if collect_missing:
        text = re.sub(r"(collect_missing_techs = )0x[0-9A-Fa-f]+", r"\g<1>0x%X" % collect_missing, text)
    if game_state_global:
        text = re.sub(r"(game_state_global = )0x[0-9A-Fa-f]+", r"\g<1>0x%X" % game_state_global, text)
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
