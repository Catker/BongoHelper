# BongoHelper（BongoCat 小助手）

**By Lvv** · 当前版本：**v1.4.1**（2026-12-25）

面向 Windows 平台 BongoCat（Steam AppID `3419430`，x64 Unity Mono）的免鼠标后台辅助工具。不占用宿主鼠标或键盘，游戏无需保持前台即可运行。

---

## 交付物

当前版本本地构建输出位于 `dist/v1.4.1/`（默认不入 Git 仓库，可通过 `python build_exe.py` 重新生成）：

| 文件 | 说明 |
|---|---|
| `dist/v1.4.1/bongo-gui-v1.4.1.exe` | 图形控制面板（无控制台窗口，含全部功能） |
| `dist/v1.4.1/bongo-auto-v1.4.1.exe` | 命令行版（自动点击、自动开箱、解除冷却、只读状态） |
| `dist/v1.4.1/SHA256SUMS.txt` | 交付物 SHA-256 校验清单 |

---

## 快速使用

### 1. GUI 控制面板

先启动 BongoCat，再运行 `dist/v1.4.1/bongo-gui-v1.4.1.exe`（或从源码执行 `python tools/bongo_gui.py`）。若提示权限不足，请右键以管理员身份运行。

面板按 7 张功能卡组织（默认窗口 `1100×880`，最小 `920×620`）：

1. **Pets 余额与宝箱状态**：实时显示 Pets 余额及普通宝箱 / 表情宝箱状态；支持 `1万` / `10万` / `100万` 预设或自定义正整数，经管道串行增加 Pets（带静默窗口与精确差值确认，上限 `2,147,483,646`）。
2. **自动点击**：开关持续打鼓、速度滑块（`1.0`–`12.0` 次/秒，默认 `4.0`）以及「仿真节奏」（快慢变化与不规则停顿）。
3. **开箱与合成**：
   - **自动开箱**：普通/表情宝箱就绪且余额足够时在 Unity 主线程自动开启。
   - **解除冷却**：跳过等待倒计时（仍需 Steam 凭证与足够 Pets），关闭开关或退出程序时恢复本次改动。
   - **自动合成**：同品质重复道具满 10 件时自动合成更高品质（每种至少保留 1 件），内置对 Steam 实时物品定义的预检保护。
4. **自动解锁 PawPass**（默认关闭，连接后即只读显示当前赛季与领奖进度；开启开关后展开设置）：
   - **自动领取有资格的奖励**：依次自动领取所有已加入赛季（含当前与往期未领完）已达标的免费/高级通行证奖励，不绕过付费限制，且与自动合成/手动领奖/回收站自动互斥。
   - **点击数不足双模式联动**：
     - **`Pets 增额补齐`**（默认）：按当前活跃赛季点击缺口复用 Pets 增额通道一次性补齐点击数，带增额后进度核对与上限保护，秒级达标并立即领取。
     - **`联动自动点击`**：点击数不足时自动开启「自动点击」持续打鼓，边达标边领奖，全部达标后自动恢复关闭（若原本已开启或用户手动关闭则尊重原状态）。
   - **全领完自动等下一期**：当前全部可领奖励领完后进入低占用待机，持续监听新赛季开启、Steam 免费资格发放或购买高级通行证，有新可领奖励时自动唤醒处理。
5. **消耗品锁定与库存显示**：
   - **实时库存显示**：连接游戏后自动只读显示全部消耗品数量（如 `烟花`、`雪球` 及后续新消耗品）与总数，无需开启锁定开关。
   - **消耗品锁定**（默认关闭，开启后展开设置）：支持逐项勾选（默认预选烟花与雪球）或一键 `全部锁定`；锁定后使用消耗品仍完整保留动画、联机广播与成就计数，但跳过 Steam 消耗扣减，关闭或退出时自动还原。
6. **队友互助**：
   - **帮队友开箱**：花自己的 Pets 帮选中队友开箱，支持弹窗「选人」或一键「全队自动」。
   - **赛博活佛**：自动随机搜索并加入全球公开房间，帮房内所有可送箱队友开箱。
   - **Pets 不足自动补**：`赛博活佛` 子开关（默认关闭），房间内余额不足送箱时按顶部数量自动补齐并继续送箱；遇未确认结果或触及上限时自动关闭防重复扣发。
7. **花式摆阵**（默认关闭，开启开关后展开全部设置；关闭开关时收起面板并暂停后台自动重排）：
   - **9 种创意阵型**：`♥ 爱心`、`猫头轮廓`、`★ 五角星`、`◎ 众星捧月`、`彩虹拱门`、`▲ 金字塔`、`螺旋阵`、`波浪阵`，以及支持英文字母/数字/符号/中文的 **`Aa 摆字`**（内置 `CAT` / `666` / `♥` / `猫` 快捷词）。
   - **规模与主猫 C 位**：支持 `紧凑` / `适中` / `铺满` 三档规模；勾选 `含主猫` 后主猫自动坐镇爱心中心、猫鼻、星心、捧月圆心、金字塔顶等 VIP 位置。
   - **人数变动自动重排与撤销**：开启 `变动重排`（默认开启）后，房间有人进出或隐藏状态变化时自动静态重排阵型（零持续渲染占用、不发点击脉冲）；支持一键 `撤销` 恢复排布前的位置、旋转与朝向。

右侧为三标签页日志面板（`运行日志` / `合成日志` / `聊天记录`），支持跟随、复制、清空、一键打开日志目录、聊天记录 `.txt` 导出以及「成员进出」提示开关。

### 2. 命令行客户端

```powershell
# 自动打鼓 + 自动开箱（持续运行）
dist\v1.4.1\bongo-auto-v1.4.1.exe

# 常用参数（同样适用于 python tools/bongo_auto.py）
dist\v1.4.1\bongo-auto-v1.4.1.exe --no-open                    # 只打鼓
dist\v1.4.1\bongo-auto-v1.4.1.exe --open-only                  # 只在开箱时补脉冲，不持续打鼓
dist\v1.4.1\bongo-auto-v1.4.1.exe --rate 6 --simulate          # 仿真节奏，长期平均 6 次/秒
dist\v1.4.1\bongo-auto-v1.4.1.exe --no-cooldown                # 跳过开箱倒计时
dist\v1.4.1\bongo-auto-v1.4.1.exe --dry-run                    # 只读状态，不做任何操作
dist\v1.4.1\bongo-auto-v1.4.1.exe --version
```

此外源码中保留纯点击无注入命令行脚本 `python tools/bongo_autopick.py`（支持 `--rate`、`--simulate`、`--taps`、`--once`、`--duration`）。

---

## 工作原理概览

- **点击与 Pets 增额（零注入）**：连接游戏内置命名管道 `\\.\pipe\BongoCatxTheFarmerWasReplaced`（2 字节大端长度 + UTF-16LE 数字帧），由游戏 `Ipc.Update` 在主线程喂入 `Cat.Tap` / `Pets.AddPet`（并经 `Pets._onPetsAdded` 同步累计 `PawPassManager.AddTaps`）。
- **主线程开箱与送礼**：`tools/bongo_core.py` 与 `tools/bongo_engine.py` 在运行时解析 Mono 元数据并生成 x64 跳板（keystone），借用 `GlobalKeyHook.OnKeyPressed` 委托在 Unity 主线程安全调用 `Shop.OnClick` / `OpenChestForMember.OnClicked`；程序退出时恢复原委托入口。
- **托管伴生组件（`tools/managed/`）**：
  - `BongoMatchmaking.dll`（源码 `BongoMatchmaking.cs`）：封装 Steam 全球公开大厅查询，供「赛博活佛」随机选房。
  - `BongoExchangeV5.dll`（源码 `BongoExchange.cs`）：在 Mono 内执行重复道具自动合成与 Steam 实时定义/标签预检。
  - `BongoArrange.dll`（源码 `BongoArrange.cs`）：在 Unity 主线程按弧长重采样排布创意阵型与点阵摆字，支持撤销快照与基于协程的成员变动静默自动重排。
  - `BongoChatV2.dll`（源码 `BongoChat.cs`）：订阅 Steam 房间聊天、自己与成员进出房、房间元数据及玩家昵称更新事件，通过 seqlock 环形缓冲区同步至 GUI 聊天面板与本地日志。
  - `BongoConsumable.dll`（源码 `BongoConsumable.cs`）：纯托管拦截表情轮盘消耗品按钮与雪球瞄准消耗路径，锁定期间使用不扣减 Steam 库存，关闭或退出自动还原。
  - `BongoPawPass.dll`（源码 `BongoPawPass.cs`）：在 Unity 主线程协程内实时同步 PawPass 赛季进度与未领档位，按序安全调用原生 `PawPassMilestone.Claim` 领取有资格的奖励，并支持新赛季免费资格触发检查与待机监听。
- **不要并发运行多个实例**：多个实例会争抢同一命名管道与委托入口。

---

## 日志与排错

- **GUI 运行日志**：`%LOCALAPPDATA%\BongoHelper\logs\bongo-gui.log`（自动轮转，单文件上限 2 MB，保留 3 份备份）；房间聊天记录同步保存至 `bongo-chat.log`（上限 5 MB，保留 5 份备份）。
- **GUI 崩溃日志**：未捕获异常写入 `%USERPROFILE%\bongo-auto-error.log` 并弹出错误提示。
- **连接失败 / 权限不足**：确认 `BongoCat.exe` 已启动；若游戏以管理员权限运行，助手也需以管理员身份运行。

---

## 开发、测试与构建

环境要求：Windows x64、Python 3.12（依赖 `keystone-engine`、`pywin32`、`PyInstaller`、`pytest`）；重编 C# 伴生 DLL 需本机已安装 BongoCat（默认 `D:\Program Files (x86)\Steam\steamapps\common\BongoCat\BongoCat_Data\Managed`）与 `.NET Framework 4` `csc.exe`。

```powershell
# 1. 运行全部离线单元测试（不依赖游戏进程）
pytest -q

# 2. 若修改了 tools/managed/*.cs，先重编伴生 DLL 并刷新 *.build.json 哈希
python tools/managed/build_matchmaking.py
python tools/managed/build_exchange.py
python tools/managed/build_arrange.py
python tools/managed/build_chat.py
python tools/managed/build_consumable.py
python tools/managed/build_pawpass.py

# 3. 打包单文件可执行程序（输出至 dist/v<version>/，中间产物在 build/v<version>/）
python build_exe.py           # 同时构建 cli 与 gui；也可指定 cli 或 gui

# 4. 校验打包产物（字节码等价、伴生 DLL 哈希、Windows 版本资源、图标、CLI 自检及 SHA256SUMS）
python build/v1.4.1/verify_release.py
```

升级版本时，修改 [`tools/bongo_version.py`](tools/bongo_version.py) 并同步更新根目录 [`version_info.txt`](version_info.txt)（需与 `build_exe.version_resource("gui")` 一致，`tools/test_version.py` 会校验）。

---

## 目录结构与相关文档

```text
BongoHelper/
├── AGENTS.md                 # AI Agent 协作规则与当前项目状态入口
├── LICENSE                   # MIT 开源协议
├── README.md                 # 本文（使用说明、架构概览与构建流程）
├── build_exe.py              # PyInstaller 双目标打包脚本
├── pytest.ini                # 显式测试收集清单（17 个自有测试文件）
├── version_info.txt          # 当前 GUI 版本资源镜像（与 test_version.py 对齐）
├── docs/releases/            # 全版本发布说明归档（RELEASE_v1.1.0.md ~ RELEASE_v1.4.1.md）
├── tools/                    # Python 源码、单元测试、icons (assets/) 与 C# 伴生组件 (managed/)
├── dist/v1.4.1/              # 本地可执行交付物与 SHA256SUMS.txt（.gitignore 忽略）
├── build/v1.4.1/             # 当前版本打包校验脚本、verification.json 与 version_info
└── analysis/                 # 本地历史逆向分析与排查归档（.gitignore 忽略）
```

- 最新版本变更：[`docs/releases/RELEASE_v1.4.1.md`](docs/releases/RELEASE_v1.4.1.md)（及前期版本 [`RELEASE_v1.4.0.md`](docs/releases/RELEASE_v1.4.0.md)、[`RELEASE_v1.3.1.md`](docs/releases/RELEASE_v1.3.1.md)、[`RELEASE_v1.3.0.md`](docs/releases/RELEASE_v1.3.0.md)、[`RELEASE_v1.2.3.md`](docs/releases/RELEASE_v1.2.3.md)、[`RELEASE_v1.2.2.md`](docs/releases/RELEASE_v1.2.2.md)、[`RELEASE_v1.2.1.md`](docs/releases/RELEASE_v1.2.1.md)、[`RELEASE_v1.2.0.md`](docs/releases/RELEASE_v1.2.0.md)）
- 本地早期逆向原理档案（2026-10-23，v1.0–v1.1）：`analysis/BONGO_AUTOPICK.md`（若本地存在）

---

## 免责声明与开源协议

- **非官方声明**：本项目为面向学习与技术交流的第三方开源辅助工具，与 *BongoCat*、其开发商 Irox Games 及 Valve / Steam 之间不存在任何隶属、合作、授权或背书关系。
- **使用风险自担**：本工具涉及与运行中的本地游戏进程交互；因游戏后续版本更新、系统环境差异、不当使用或第三方平台政策调整所引发的任何程序异常、数据损失或账号风险，均由使用者自行评估并承担全部责任，作者不对任何直接或间接损失负责。
- **合规边界**：请勿将本项目用于商业牟利、恶意干扰多人房间其他玩家体验或任何违反当地法律法规及平台服务条款的用途。如相关权利方认为本项目存在不妥之处，请通过 GitHub Issue 联系处理。
- **开源协议**：本项目采用 [MIT License](LICENSE) 开源，软件按「现状（AS IS）」提供，不附带任何明示或暗示的担保。
