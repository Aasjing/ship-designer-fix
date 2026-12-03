# third_party/minhook

这里放 [MinHook](https://github.com/TsudaKageyu/minhook)（MIT / BSD 二选一），用来装 inline hook。
没有它时工程照样编译，只是 `hook_setup_ui = yes` 会在日志里说"后端不可用"。

## 放什么

```
third_party/minhook/
  include/MinHook.h
  src/buffer.c  hook.c  trampoline.c  hde/hde64.c  hde/hde64.h  hde/table64.h  ...
```

即官方 release 压缩包里 `include/` 与 `src/` 两个目录原样拷过来（版本 1.3.x 均可）。

## 编译

```bat
:: CMake
cmake -S . -B build -DGSE_WITH_MINHOOK=ON
cmake --build build --config Release

:: 或者直接开 gamesetup_ext.vcxproj —— 它已经加了条件项，
:: third_party\minhook\src 里有文件时自动编进来并定义 GSE_WITH_MINHOOK。
```

## 为什么用它而不是自己写

inline hook 需要长度反汇编（把被覆盖指令搬到 trampoline），这是 MinHook / Detours 已经解决的东西；
自己写等于重造并引入一堆崩溃点。本工程的 `src/hook.h` 只是一层薄封装，换 Detours 也只需要改
`src/hook_minhook.cpp` 一个文件。
