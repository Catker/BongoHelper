# AGENTS.md — BongoHelper

Windows 下的 BongoCat（Steam AppID `3419430`，x64 Unity Mono）免鼠标后台辅助工具，提供 GUI 控制面板与命令行客户端，支持自动点击、自动开箱、解除冷却、Pets 增额、自动合成重复道具、自动解锁 PawPass 奖励（支持 Pets 增额补齐与自动点击双模式联动及领完等下一期）、消耗品锁定与实时库存显示、帮队友开箱、「赛博活佛」自动换房送箱、「花式摆阵」创意阵型/点阵摆字排布及房间聊天记录留存与导出。

## 常用命令（在项目根目录执行）

- 跑全部自有测试：`pytest -q`（由 `pytest.ini` 显式选中 17 个文件，排除 `tools/ida-pro-mcp`）
- 直接运行源码：`python tools/bongo_gui.py` / `python tools/bongo_auto.py` / `python tools/bongo_autopick.py`
- 重编托管伴生 DLL（修改 `tools/managed/*.cs` 后必跑）：
  - `python tools/managed/build_matchmaking.py`
  - `python tools/managed/build_exchange.py`
  - `python tools/managed/build_arrange.py`
  - `python tools/managed/build_chat.py`
  - `python tools/managed/build_consumable.py`
  - `python tools/managed/build_pawpass.py`
- 打包单文件 exe：`python build_exe.py`（可选参数 `cli` 或 `gui`）
- 离线校验打包产物：`python build/v<ver>/verify_release.py`（如 `python build/v1.4.1/verify_release.py`）

## 技术栈

- Python 3.12、Tkinter、keystone-engine、pywin32、PyInstaller、pytest
- .NET Framework 4 `csc.exe`（`/langversion:5 /nostdlib+` 编译 Mono C# 伴生 DLL，引用游戏目录 `BongoCat_Data\Managed\*.dll`）

## 目录与关键约定

- `tools/`：全部 Python 源码与 17 个自有 `test_*.py`。新增测试文件时须同步更新 `pytest.ini` 和 `tools/test_collection.py` 中的 `OWN_TESTS`。
- `tools/managed/`：现役伴生组件为 `BongoMatchmaking.dll`、`BongoExchangeV5.dll`、`BongoArrange.dll`、`BongoChatV2.dll`、`BongoConsumable.dll` 与 `BongoPawPass.dll`，源码与 DLL 的 SHA-256 记录在对应 `*.build.json` 中，打包与发版校验会强制核对；修改可能已加载进运行中游戏 Mono AppDomain 的伴生组件时，应递增程序集/类名版本（如 `BongoExchangeV4` → `BongoExchangeV5`）以避免热加载缓存冲突。
- `tools/assets/`：打包与 GUI 所需的图标资源（`bongo_helper.ico`、`bongo_helper_24.png`）。
- **版本单一真源**：`tools/bongo_version.py`。升级版本时须同步更新根目录 `version_info.txt`（需与 `build_exe.version_resource("gui")` 逐字一致，由 `tools/test_version.py` 校验）。
- **源码与已打包 exe 字节码强校验**：`build/v<ver>/verify_release.py` 逐模块比对 `dist/v<ver>/*.exe` 内嵌字节码与 `tools/*.py`。修改任何被打包的 `.py` 后须重新 `python build_exe.py` 并更新 `SHA256SUMS.txt` / `verification.json`（`verify_release.py --write`）。
- **安全与运行边界**：
  - 点击与 Pets 增额仅通过游戏命名管道 `\\.\pipe\BongoCatxTheFarmerWasReplaced` 发送，不模拟鼠标/键盘，不直接改写货币字段。
  - Unity 主线程调用（开箱、送礼、托管组件）通过委托跳板执行，退出时恢复原入口指针。
  - GUI 运行日志写入 `%LOCALAPPDATA%\BongoHelper\logs\bongo-gui.log`，未捕获异常写入 `%USERPROFILE%\bongo-auto-error.log`。
- **Git 仓库**：GitHub 仓库 `Catker/BongoHelper`（默认分支 `main`）；`dist/`、`build/*/work/`、`build/v*/*.spec`、`analysis/`、第三方调试工具（`tools/x64dbg/`、`tools/ida-pro-mcp/`、`tools/x64dbgMCP/`）及本地工作区配置已列入 `.gitignore`。
- `docs/releases/`：全版本发布说明归档（`RELEASE_v<ver>.md`），新发版文档统一放入此目录。
- `analysis/`：本地逆向分析与故障排查归档（不入库，不作为现役功能说明）。

## 当前状态（2026-12-25）

- 现役版本：`v1.4.1`，本地交付物位于 `dist/v1.4.1/`（`bongo-gui-v1.4.1.exe`、`bongo-auto-v1.4.1.exe`、`SHA256SUMS.txt`）。
- 本地验证：`pytest -q`（601 passed, 513 subtests passed）与 `python build/v1.4.1/verify_release.py` 全部通过。
- 使用说明与架构概览见 [README.md](README.md)，本版变更详情见 [RELEASE_v1.4.1.md](docs/releases/RELEASE_v1.4.1.md)。
