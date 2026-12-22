# BongoCat Helper v1.3.0

Date: 2026-12-22. By Lvv.

Adds **消耗品锁定与实时库存显示** (Consumable Lock & Live Consumable Counter) and **房间聊天记录** (Room Chat Listener, Auto-Logging & Export) to the GUI control panel.

## Highlights

- **Consumable Lock (`消耗品锁定`, `tools/managed/BongoConsumable.cs` -> `BongoConsumable.dll`, `tools/bongo_consumable.py`)**:
  - Pure managed Unity interception (zero native JIT code patching) that wraps `EmoteDonut._entries` consumable `Button.onClick` handlers on the Unity main thread and cleanly restores every button and `SnowballAimer._source` on toggle-off, disconnect, or exit (`Active = 0`, `ShutdownRequested = 1`).
  - Supports **per-item selection** (pre-selected **烟花** `#903` and **雪球** `#1850` plus automatic discovery of future `itemslot:consumable` items) and one-click **全部锁定**.
  - Non-snowball consumables (e.g. fireworks/rockets) keep full particle VFX, `SteamMultiplayer.SendEmote` lobby broadcast, and achievement tracking while skipping `EmoteDonutEntry.Consume()`.
  - Snowball consumables use a hidden proxy `EmoteDonutEntry` on `SnowballAimer._source` so aiming, throwing, screen/cat splat VFX, and `SteamMultiplayer.SendSnowball` broadcast work normally without calling `SteamInventory.ConsumeItem`, including seamless lock/unlock mid-aim.
  - Displays live saved-use count (`累计省下 N 次消耗`) and logs a non-spammy first-use confirmation per item.
- **Always-Visible Live Consumable Stock Display (`tools/bongo_engine.py`, `tools/bongo_gui.py`)**:
  - Shared `_inventory_quantities()` read-only memory snapshot with `chest_tokens()` and passive `Bridge.consumable_inventory()` discover `CatInventory.Instance.Items` consumables and read real-time `DisplayedItemAmount` (`total - Consumed`) + wheel equipped status without loading any DLL when locking is OFF.
  - Collapsed card displays a compact live stock strip (`烟花 12 · 雪球 5` / `共 17 个`), while expanding the lock card smoothly transitions to per-item rows (`余 12 · 轮盘中`) with total count in the toolbar.
- **Room Chat Recorder & Export (`聊天记录`, `tools/managed/BongoChat.cs` -> `BongoChat.dll`, `tools/bongo_chat.py`)**:
  - Passive managed listener (`RoomChatV1`) subscribing to Steam lobby chat (`Channel == 3`) and room enter/leave events via a seqlock-protected UTF-8 ring buffer.
  - Adds a third `聊天记录` tab with unread indicator, room banners (suppressing empty room churn during `赛博活佛`), automatic rotating journal persistence (`%LOCALAPPDATA%\BongoHelper\logs\bongo-chat.log`), copy, clear, and UTF-8 `.txt` export (`导出`).

## Deliverables

- GUI: `dist/v1.3.0/bongo-gui-v1.3.0.exe`
- Console: `dist/v1.3.0/bongo-auto-v1.3.0.exe`
- Checksums: `dist/v1.3.0/SHA256SUMS.txt`

## Validation

- All **583 Python tests** (and **513 subtests**) pass (`pytest -q`), including new suites in `tools/test_chat.py` (8 tests) and `tools/test_consumable.py` (11 tests) covering catalog parsing, passive read-only inventory reads, seqlock tearing detection, worker sync/polling, bridge shutdown cleanup, and real-Tk GUI controls.
- Packaged executables pass `python build/v1.3.0/verify_release.py` (source-vs-bytecode equivalence including `bongo_chat` and `bongo_consumable`, companion DLL & C# source SHA-256 verification for all 5 managed companions, Windows version `(1, 3, 0, 0)`, embedded icons, CLI `--version`/`--help`, and `SHA256SUMS.txt` digest match).
