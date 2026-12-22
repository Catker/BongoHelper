# BongoCat Helper v1.3.1

Date: 2026-12-22. By Lvv.

Adapts **自动合成** (Automatic Duplicate Exchange) to the 2026-12-22 BongoCat `Assembly-CSharp.dll` refactor (`BongoExchangeV5.dll` / `DuplicateExchangeV5`).

## Root Cause & Fix

- **Upstream `ItemExchange` & `SteamItemRuntime` refactor (`Assembly-CSharp.dll` 2026-12-22)**:
  - `ItemExchange.ExcludeEventItems` / `AllowFavoriteItems` public properties were removed in favor of private `PlayerPrefsToggle` fields `_excludeEventItems` and `_allowAutoSlotFavorites`.
  - `ItemExchange._exchanges` moved onto the new `BongoCat.Steam.Exchanges.ExchangeTransaction` component (`ItemExchange._transaction._exchanges`).
  - `ItemExchange._currentCategoryTabIndex` was removed in favor of `_categoryTabs` (`Tabs.CurrentTab` / `Tabs._currentTab`) and `_tabGroups` (`List<ExchangeGroup>`), and `Tabs.OpenTab` now runs a `0.12s` DOTween fade (`_fadeDuration > 0f`).
  - `SteamItemRuntime.QualityCategoryWithInfo` was removed and replaced by `SteamItemRuntime.ExchangeGroup` (`None` / `Cosmetics` / `Emotes`) paired with `QualityCategory`; `SteamItemRuntime.CurrentlyInTrash` and `Steam.TrashCan.InTrashMode` were added.
- **Managed companion upgrade (`BongoExchangeV5.dll` / `DuplicateExchangeV5`)**:
  - Reads `_excludeEventItems` and `_allowAutoSlotFavorites` via reflection and queries `UnityEngine.PlayerPrefs` using each toggle's `_playerPrefsKey` / `_defaultValue` so user filters are respected even before the Exchange panel has been opened (`Awake()`).
  - Resolves exchange recipes from `ItemExchange._transaction._exchanges` (with reflection fallback to legacy `ItemExchange._exchanges`), validates slots via `QualityCategory` + `ExchangeGroup`, and preserves full Steam live tag-based generator pre-flight checks.
  - Finishes any active tab fade before snapshotting `_oldTab`, stays on the current tab when it already belongs to the target `ExchangeGroup`, and uses `Tabs.ShowTab(tab, false)` for synchronous cross-group switching and restoration without fade lag.
  - Guards against the new Trash Can workflow: blocks with `user_trash` (`检测到游戏内正在使用回收站，等待完成后继续`) when `TrashCan.Instance.InTrashMode` is active and blocks with `reserved_items` if any item has `CurrentlyInTrash != 0`.
  - Bumped companion assembly from `BongoExchangeV4.dll` / `DuplicateExchangeV4` to `BongoExchangeV5.dll` / `DuplicateExchangeV5` so it loads cleanly in Mono even if an earlier V4 assembly was already loaded in the same running BongoCat process.

## Deliverables

- GUI: `dist/v1.3.1/bongo-gui-v1.3.1.exe`
- Console: `dist/v1.3.1/bongo-auto-v1.3.1.exe`
- Checksums: `dist/v1.3.1/SHA256SUMS.txt`

## Validation

- All **584 Python tests** (and **513 subtests**) pass (`pytest -q`), including updated V5 companion path/class checks and the new `user_trash` blocked-state test in `tools/test_exchange.py`.
- **29 managed V5 scenarios** (**93 assertions**) pass against a 2026-12-22 `ItemExchange` / `ExchangeTransaction` / `Tabs` (`_fadeDuration = 0.12f`) / `PlayerPrefsToggle` / `TrashCan` harness, covering un-awoken `PlayerPrefs` filters, synchronous cross-group tab switch & error restore, mid-fade completion, `TrashCan` guards, destroyed/null transaction fail-closed handling, live Steam generator tag validation, and all 8 quality/group recipes.
- Offline Mono verification against BongoCat's shipped `mono-2.0-bdwgc.dll` and 2026-12-22 `Assembly-CSharp.dll` confirms V4/V5 AppDomain coexistence, `DuplicateExchangeV5.Initialize()` pinning, exact field offsets, and JIT compilation of all 29 receiver methods.
- Packaged executables pass `python build/v1.3.1/verify_release.py` (source-vs-bytecode equivalence, companion DLL & C# source SHA-256 verification for all 5 managed companions including `BongoExchangeV5.dll`, Windows version `(1, 3, 1, 0)`, embedded icons, CLI `--version`/`--help`, and `SHA256SUMS.txt` digest match).
