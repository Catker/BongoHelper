# BongoCat Helper v1.4.0

Date: 2026-12-22. By Lvv.

Adds **自动解锁 PawPass** (Automatic PawPass Reward Unlock & Claim) with dual click-supplement coordination (`Pets 增额补齐` / `联动自动点击`) and automatic waiting for the next season once all eligible rewards are claimed.

## What's New

- **Managed PawPass Companion (`BongoPawPass.dll` / `BongoHelper.PawPassAutoV1`)**:
  - Runs a lightweight Unity main-thread watcher coroutine (`WatchLoop`) started via a single trampoline `Sync()` call; subsequent state refreshes and milestone claims require zero pipe pulses and never send unintended taps while idle.
  - Publishes atomic seqlock snapshots (`PassesUtf8`, `Ready`, `State`, `ClaimedCount`, `LastClaimed*`) covering every playable season's dates, ownership (`HasFreePass` / `HasPremiumPass`), live Steam stat progress (`PawPassManager.TapsFor`), claimable vs locked counts, and exact tap shortfalls.
  - Claims one eligible, tap-unlocked milestone at a time via native `PawPassMilestone.Claim`, mirrors `AchievementStats.IncrementItems()`, `SteamItemRuntime.OnItemUpdated`, `CatInventory.UpdateVisuals()`, `PawPassManager.Refresh()`, and `StatsAndAchievements.Client.StoreStats()` without flooding popups.
  - Guards against concurrent in-game user actions (`PawPassManager._isClaimingAll`, `_pendingUnlock`, `ItemExchange._isExchanging` / `HasItemsSlotted`, `TrashCan.InTrashMode`), handles claim timeouts safely, and periodically triggers `Inventory.Client.GrantPromoItems` when a newly started season is awaiting its Steam `FreeKey`.
- **Dual Click-Supplement Modes (`tools/bongo_pawpass.py`, `tools/bongo_gui.py`)**:
  - **`Pets 增额补齐`（默认）**：当当前活跃赛季点击数不足时，按精确缺口复用现有 `_pets_loop` 管道补齐点击数（经游戏 `Ipc.Update` → `Cat.Tap` → `Pets.AddPet` → `PawPassManager.AddTaps` 链路同步累计）；补齐确认后自动发起刷新核对，若进度未增长、结果未确认或接近 `PETS_LIMIT` 则安全暂停（fail-closed）防重复扣发。
  - **`联动自动点击`**：当点击数不足且「自动点击」未开启时自动联动开启打鼓，边达标边领奖，全部达标后自动恢复关闭；若用户原本已开启「自动点击」或中途手动关闭，严格尊重用户状态不抢控。
- **All-Claimed Wait for Next Season & Passive Preview**:
  - Connects passively to `PawPassManager` + Steam inventory (`Bridge.pawpass_passive_summary()`) to show live season & claim status on the collapsed GUI card even while the switch is OFF (zero DLL load, zero taps).
  - Once all eligible rewards across joined seasons are claimed, transitions cleanly to **等待下一期** (displaying upcoming season start date when available) and wakes automatically when a new season starts/joins or Premium Pass is unlocked.
  - Serializes cleanly with **自动合成** (`_exchange_loop`), **Pets 增额**, **自动开箱**, and **赛博活佛** so Steam inventory exchanges never overlap.

## Deliverables

- GUI: `dist/v1.4.0/bongo-gui-v1.4.0.exe`
- Console: `dist/v1.4.0/bongo-auto-v1.4.0.exe`
- Checksums: `dist/v1.4.0/SHA256SUMS.txt`

## Validation

- All **601 Python tests** (and **513 subtests**) pass (`pytest -q`), including 17 new tests in `tools/test_pawpass.py` covering snapshot parsing, season date windows, multi-season planning, seqlock tearing, passive summary reading, both `Pets 增额补齐` & `联动自动点击` coordination, stall/limit guards, exchange serialization, reconnect session counting, and real Tk GUI card behavior.
- Offline Mono verification against BongoCat's shipped `mono-2.0-bdwgc.dll` and 2026-12-22 `Assembly-CSharp.dll` confirms `BongoPawPass.dll` loads cleanly, all 21 fields on `PawPassAutoV1` resolve, all 34 methods JIT-compile, and `Initialize()` succeeds.
- Live read-only check against running `BongoCat.exe` confirms `Bridge.pawpass_passive_summary()` accurately reads all 4 seasons (`2609`–`2612`) and reports `wait_next` once all eligible milestones are claimed.
- Packaged executables pass `python build/v1.4.0/verify_release.py` (source-vs-bytecode equivalence across 15 CLI / 17 GUI modules — 18 distinct packaged Python modules — companion DLL & C# source SHA-256 verification for all 6 managed companions including `BongoPawPass.dll`, Windows version `(1, 4, 0, 0)`, embedded icons, CLI `--version`/`--help`, and `SHA256SUMS.txt` digest match).
