# Ship Designer Fix (ship-designer-fix)

版本 **0.1.3**。安装包在 Releases 里：`ship-designer-fix-0.1.3.zip`（清单在最外层，旁边是 DLL）。

修 Stellaris 舰船设计器里「自动装配 / 填充空槽」把**没研究出来的部件**放进槽里，
然后槽位 tooltip 弹 `§R缺少必要的科技：…§!` 的问题。

状态：**已生效**（2026-11-27 实测：点「填充空槽」后可以正常保存）。4.6.2 已重定位并重建 DLL，
启动游戏确认 DLL 加载 + 两个 hook 装上；设计器里的实际操作尚未重测（见文末「实测结果」）。
做法：`ComponentIsAllowedOnSlot` 记录“这个槽能造哪些档”，保存校验前把造不了的槽换成能造的那档；
连一个能造的都没有的槽就清空（`fallback_clear`）。

## 结论（4.5 反编译，4.6 已核到对应代码）

提示文本 `COMPONENT_CANT_BUILD_MISSING_TECH`（`main_3_l_simp_chinese.yml:898` =
`§R缺少必要的科技：$TECHS$§!`）在整个反编译里**只有一处**会拼出来：

`NShipDesignUtil::CanBuildComponent(...)`，条件是该函数第 5 参数（原因 CString）非空且
`CTechnologyPrereqNodeAnd::IsValidFor(tpl->prerequisites, country, 0, 0)` 为假。
而给它传原因串的只有一个地方：**槽位 tooltip**（`TOOLTIP_REQUIRED_COMP_SLOT_INSTANT`）。

所以现象的本质是：**按钮把「你造不了的部件」放进了槽**，鼠标划过去才弹这句。

两处标准不一致：

| 路径 | 选件函数 | 查科技？ |
|---|---|---|
| 手动点列表里的部件 | `CShipDesigner::GetTemplateForSlot` | **查**（逐个 `ComponentIsAllowedOnSlot` → `CanBuildComponent`） |
| 填充空槽 `ApplySelectedElementOnAllEmptySlots` | `CComponentSet::GetTemplateForSlot` | **不查**，只有 `slot_size == tpl.size && slot_type == tpl.type` 就返回**数组里第一个匹配** |
| 自动装配 `CShipDesignerBase::FinishShipDesign` | required 部件走带国家的 `CComponentSet::FindBestRequiredComponent`；武器/设施走 `AddWeaponsToGrowthStage` / `AddUtilities` / `UpgradeComponents`(`FindBestUpgrade`) | required 那步查，武器/设施那步不查 |

一个 `component_set` 里堆着几十上百个科技档（游戏数据实测：`power_core` 104 个、
`combat_computers` 111 个、`thruster_components` 61 个，每档带
`prerequisites = { "tech_xxx" }` + `potential = {...}`），所以「第一个匹配」撞上没研究的档
纯看加载顺序 —— 这就是「有时」；改 mod（往同一个 set 加模板）会改变顺序，所以更常见。

附带一个次要 bug：`CanBuildComponent` 取的国家是 `CGameState::GetLocalObserved()`
（本机观察国），不是设计图归属国，只有 `EDesignOwner == 1`（联邦）分支才枚举成员。
联邦设计 / 观察者视角下可能误报。

## 4.6.2 (build 0x6B12A621) 地址表

定位方法：唯一的字符串 + RIP 引用反查（`tools/adapt.py` 可复现）。

| 用途 | RVA | 依据 |
|---|---|---|
| `NShipDesignUtil::CanBuildComponent` | **0xFAE090** | 引用 `COMPONENT_CANT_BUILD_MISSING_TECH` |
| `CGameState::GetLocalObserved` | 0x303740 | 该函数里 `mov rcx,[g_CurrentGameState]; call` |
| `CComponentTemplate::IsAllowed` | 0x723A90 | 同上，第 2 个 call |
| `CComponentTemplate::IsValidForCountry` | 0x7220F0 | `param_2==0` 分支 |
| `CTechnologyPrereqNodeAnd::IsValidFor` | 0xB21530 | 科技校验本体 |
| `CTechnologyPrereqNodeAnd::CollectAllMissingTechs` | 0xB21A60 | `IsValidFor` 后、遍历同一子节点数组（`+0x10/+0x1C`）调虚表 `+0x18` |
| `g_CurrentGameState` | 0x3359B98 | `mov r13,[rip+0x23abac5]` |
| 模板里 prerequisites 节点偏移 | **+0x2D0** | `lea r12,[rdi+0x2d0]`（4.5 是 +0x288） |
| `CCountry::AddRequiredComponentsToShipDesign` | 0x7E32D0 | 引用 `invalid component template for ship design` |

## 第一版做了什么

`src/anchors.cpp`：detour `CanBuildComponent`。
- 前 40 次调用打参数 + **调用者地址**（`stellaris.exe+偏移`）
- 只对 `结果=false 且有原因串` 的情况额外打一行 caller

进游戏 → 舰船设计器 → 点「填充空槽」「自动装配」→ 退出，把
`logs\ship_designer_fix.log` 发我，就能确认：
1. 放置路径的真实调用点（`ApplySelectedElementOnAllEmptySlots` / `SetComponentOnSlot` 的 RVA）；
2. 被放进槽里的模板到底缺哪几个科技。

## 下一版（真正的补丁）

TODO：hook 放置函数（`CShipDesignSection::SetComponentOnSlot` 等价物），
进入前用已知的两样东西自检：

```c
country = ((CCountry* (*)(void*)) (base + 0x302220))(*((void**)(base + 0x3340908)));
ok      = ((bool (*)(void*, void*, void*, void*)) (base + 0xB1B1B0))(
              (char*)tpl + 0x2D0, country, nullptr, nullptr);
if (!ok) 跳过这次放置;
```

不需要 `growthStage`/`slot`，因为这里只管「缺科技」这一类（也就是你看到的那句提示）。

## 构建

依赖两样东西（都不在仓库里）：

- **g++**（MinGW-w64，x86_64）：默认走 PATH 里的 `g++`，也可以用环境变量 `CXX` 指定
- **MinHook** 源码：放在 `third_party/minhook/`（含 `include/` 与 `src/`），或用 `MINHOOK_DIR` 指到别处

```bash
# ① MinHook 的 C 部分只需编一次
mkdir -p build-mingw/objhook
for f in third_party/minhook/src/*.c third_party/minhook/src/hde/*.c; do
  "${CXX:-g++}" -O2 -Ithird_party/minhook/include -Ithird_party/minhook/src \
         -c "$f" -o "build-mingw/objhook/$(basename "$f" .c).o"
done

# ② 插件本体
"${CXX:-g++}" -std=c++17 -O2 -DWIN32_LEAN_AND_MEAN -DNOMINMAX -DUNICODE -D_UNICODE \
  -DGSE_WITH_MINHOOK -Isrc -Ithird_party/minhook/include \
  -shared -static -static-libgcc -static-libstdc++ \
  src/dllmain.cpp src/plugin.cpp src/anchors.cpp src/log.cpp src/util.cpp src/hook_minhook.cpp \
  build-mingw/objhook/*.o -o ship_designer_fix.dll -lole32 -luuid
```

`tools/release.py` 干的就是这两步（外加打包发版），上面的命令等价于：

```bash
python tools/release.py --bump patch --no-push --no-release   # 只构建 + 打包
```

安装（**必须做，否则 DLL 不会被加载**）：

```bat
:: 用户：装发布包（launcher 的 Plugins 页也有 Update 按钮）
stl plugin install "ship-designer-fix-<版本>.zip"

:: 开发者：在仓库根目录执行，挂工作区这份（--link，config/ 和 logs/ 都留在工程目录）
stl plugin install "<本仓库路径>" --link

stl plugins      :: 确认列表里有 ship-designer-fix
stl launch
```

更新：清单里 `update.github` 指向本仓库，launcher 读它的 **latest release**；
tag（`v0.1.0`）比 `version` 大时提示更新，按 `update.asset`（`ship-designer-fix-*.zip`）下载安装。
发版时 zip 里放 `stl-plugin.json` + DLL（可含 `defaults/`），**版本号每次都要变**。

日志：`<插件目录>\logs\ship_designer_fix.log`（`--link` 时就在工程目录）；
写不到时兜底到 `%TEMP%\ship_designer_fix.log`。头两行会打印 `dll 路径` / `日志目录`，
用来确认跑的是不是这一份。

配置文件查找顺序：`<插件目录>\config\ship_designer_fix.ini` → `<插件目录>\ship_designer_fix.ini` → 内置默认值。

判断"真的加载了"：启动后日志里应出现
`hook CanBuildComponent 已装（0xFAE090）`。

## 运行期实测（2026-11-27，hook CanBuildComponent 打出来的）

一次「填充空槽」的日志（`logs/ship_designer_fix.log`）：

```
CANBUILD #N tmpl=...5940 owner=0 stage=... slot=...df68 -> 0     caller stellaris.exe+0x11CB97A
CANBUILD #N tmpl=...d1a0 owner=0 stage=... slot=...df68 -> 0     caller stellaris.exe+0x11CB97A
CANBUILD #N tmpl=...bd90 owner=0 stage=... slot=...df68 -> 1     caller stellaris.exe+0x11CB97A
...
CANBUILD 缺科技: tmpl=...5940 slot=...df68                      caller stellaris.exe+0x11DC278  ×370
```

读法：

| 调用者 | 是谁 | 说明 |
|---|---|---|
| `0x11CB97A`（函数 **0x11CB900**） | `CShipDesignerBase::ComponentIsAllowedOnSlot(tpl, slot, reason)` | 对**同一个槽**依次试 `…5940`(✗) `…d1a0`(✗) `…bd90`(✓) —— 这是**查科技**的选件路径 |
| `0x11DC278`（函数 **0x11DC210**） | 保存/提示用的校验（引用 `MISSING_PREREQUISITES`） | 每帧把槽里那个 `…5940` 判成“缺科技”，370 次/几秒 |
| `0x11ECB4E`（函数 **0x11EC700**） | 部件选择器列表过滤 | 只调 1 次（slot=0） |

也就是说：**放进槽里的是候选列表里的第一个（`…5940`），而同一时刻引擎自己已经算出可造的是第三个（`…bd90`）**。
这正好对上静态分析（`CComponentSet::GetTemplateForSlot` 只比 size/type、取第一个匹配）。

另外从 `ComponentIsAllowedOnSlot` 的反汇编还拿到几个 4.6 偏移：

| 字段 | 偏移 |
|---|---|
| 槽的 size / type | `slot + 0x94` / `+0x95`（`+0x95 == 4` 表示不限） |
| 模板的 size / type | `tpl + 0x228` / `+0x229` |
| designer 的 EDesignOwner | `designer + 0xB0`（4.5 是 `+0xA8`） |
| `g_CurrentIdler` | `0x3341138` |

## 下一步（真正拦截）

两条路，都不需要再猜 `CComponentSet::GetTemplateForSlot` 的地址：

**A. 记录 + 修复**（推荐）
1. hook `ComponentIsAllowedOnSlot`(0x11CB900)：凡是返回 true 的 `(slot, tpl)` 记进小表（后写覆盖）。
2. hook 校验函数 `0x11DC210`：进来时遍历 `design → sections → slots`，把“模板不满足 prereq”的槽用表里记下的可造模板替换（8 字节指针写回），然后走原函数。
   槽条目布局从 `0x11DC210` 的反汇编里读（4.5 是 `section+0x50` 数组、stride 0x20、`+8`=槽、`+0x10`=模板）。

**B. 直接改选件**：定位 `CComponentSet::GetTemplateForSlot`（还没钉住；它不调 CanBuildComponent，所以运行期日志里看不到），
替换成“在同一个 set 里找第一个 size/type 匹配且 `IsValidFor(tpl+0x2D0, 观测国)` 通过的”。

## 实测结果（2026-11-27）

```
config: dry_run=0 enabled=1 fallback_clear=1
hook ComponentIsAllowedOnSlot 已装（0x11CB900）
hook ValidateSlots 已装（0x11DC210）
REPAIR #1: 槽 0x…7148  0x…b160 -> 0x…29c0
…（10 次替换，0 次清空）
```

用户反馈：**填充空槽后能正常保存**。

4.6.1 实测（2026-12-03，build `0x6B07CC2B`，插件 0.1.1）：重定位后同样生效 ——
日志 `hook ComponentIsAllowedOnSlot 已装（0x11CD4B0）` / `hook ValidateSlots 已装（0x11DDDC0）`，
游戏内「填充空槽 + 保存」正常。

4.6.2（build `0x6B12A621`，插件 0.1.3）：地址已重定位（`ComponentIsAllowedOnSlot` 0x11D4630、
`ValidateSlots` 0x11E4F40），DLL 已重建；启动游戏确认两个 hook 都装上：
日志 `hook ComponentIsAllowedOnSlot 已装（0x11D4630）` / `hook ValidateSlots 已装（0x11E4F40）`。
**舰船设计器里的「填充空槽 + 保存」还没重新点过**，需要进一局实际验证。

## 配置（`ship_designer_fix.ini`，改完重启游戏生效）

| 键 | 默认 | 说明 |
|---|---|---|
| `dry_run` | `no` | `yes` = 只写日志不真改（想先看替换结果时用） |
| `enabled` | `yes` | 总开关 |
| `fallback_clear` | `yes` | 一个能造的档都没有的槽直接清空；改成 `no` 则保持原样（那种槽仍会挡住保存） |

## 上游仓库

| 仓库 | remote 名 | 内容 |
|---|---|---|
| `gitee.com/Aasging/ship-designer-fix` | `ship` | **本插件独立仓库**（只含本目录内容，历史独立） |
| `github.com/Aasjing/ship-designer-fix` | `gh` | 同上，GitHub 镜像 |
| `gitee.com/Aasging/dll-injection` | `origin` | 整个工作区（含本目录、`gamesetup_ext/` 与研究素材） |

工作区里改了本目录之后，同步到独立仓库的两条命令：

```bash
cd ..                                      # 回到工作区根
git subtree split --prefix=ship_designer_fix -b ship-designer-fix   # 重建独立分支
git push ship ship-designer-fix:main                                # 推到 gitee（remote 名 ship）
git push gh   ship-designer-fix:main                                # 推到 GitHub 镜像（remote 名 gh）
```

## 发版（`tools/release.py`）

一条命令做完：改版本号 → 重建 DLL → 打 `dist/<id>-<version>.zip` + `.sha256` →
提交并推 `origin` / gitee `ship` / GitHub `gh` → 发 GitHub Release 并上传两个资产。

```bash
python tools/release.py --bump patch          # 0.1.0 -> 0.1.1
python tools/release.py 0.2.0                 # 指定版本号
python tools/release.py 0.2.1 --dry-run       # 只看计划
python tools/release.py 0.2.1 --no-release    # 只提交/推送
```

保护：版本号没变会拒绝；工作区有未提交改动会拒绝（`--no-push` 时跳过这项检查）。
GitHub token 从 `git credential fill`（Windows 凭据管理器）取，不需要额外配置。

## 游戏更新后怎么适配（`tools/adapt.py`）

插件是按 exe 里的**硬地址**打钩子的，游戏一更新地址就全变。`tools/adapt.py` 用唯一字符串
重新定位三个 hook 点，并读出结构偏移和几个核对用地址（偏移通常不变，地址每次都变）：

```bash
python tools/adapt.py                      # 只打印：新地址 + 与当前常量的对照 + 结构偏移
python tools/adapt.py --exe "…\stellaris.exe"   # 游戏不在常见 Steam 位置时指定
python tools/adapt.py --apply              # 直接写回 src/anchors.h 和 stl-plugin.json 的 exe_timestamps
```

exe 路径来源：`--exe` 参数 → 环境变量 `STELLARIS_EXE` → 常见 Steam 安装位置。
脚本只依赖 `tools/peutil.py`（自带的 PE/反汇编小工具）和 `capstone`，不需要别的项目。

定位依据（都是 exe 里唯一的字符串，换版本也认）：

| 目标 | 锚点 |
|---|---|
| `NShipDesignUtil::CanBuildComponent` | `COMPONENT_CANT_BUILD_MISSING_TECH` |
| 保存校验 `validate(begin,end,ctx)` | `MISSING_PREREQUISITES` |
| `CShipDesignerBase::ComponentIsAllowedOnSlot` | 调 CanBuildComponent 且同时引用模板 `+0x228/+0x229`、槽 `+0x94` 的小函数 |

跑完 `--apply` 之后重编、`stl plugin install --link`（**注意这会重置 playset 里的开关，
装完要 `stl plugin enable <id>`**），再进游戏看日志里三条地址是否更新、两个 hook 是否装上。

已知记录：

| 游戏版本 | build | CanBuildComponent | ComponentIsAllowedOnSlot | ValidateSlots |
|---|---|---|---|---|
| 4.6.0 Corona Borealis | `0x6AF6BDEC` | 0xFA5330 | 0x11CB900 | 0x11DC210 |
| 4.6.1 | `0x6B07CC2B` | 0xFA6EF0 | 0x11CD4B0 | 0x11DDDC0 |
| 4.6.2 | `0x6B12A621` | 0xFAE090 | 0x11D4630 | 0x11E4F40 |
