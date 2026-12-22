# BongoCat Helper v1.2.1

Date: 2026-11-28. By Lvv.

Fixes a regression introduced in v1.1.31 (and carried into v1.2.0) that prevented
automatic duplicate exchange from running against live Steam item definitions.

## Root Cause & Fix

- **Steam omits `bundle` on `generator` definitions**:
  - Live inspection of Steam BuildID `26784007` confirmed that all 8 exchange recipes
    (`16..19`, `30..33`) are `type = "bundle"` pointing to `type = "generator"` IDs
    (`12..15`, `26..29`), and Steam's client-side `ISteamInventory::GetItemDefinitionProperty`
    never exposes `"bundle"` on any `generator` definition (returns empty string `""`).
  - `DuplicateExchangeV3` required a non-empty `"bundle"` property on every generator,
    so every recipe unconditionally returned `exchange_definition_unavailable`
    (`暂时无法读取合成配方，已跳过本次合成，稍后重试`).
- **Live tag-based generator validation (`BongoExchangeV4` / `DuplicateExchangeV4`)**:
  - When a `generator` / `playtimegenerator` exposes an explicit `bundle`, it continues
    to validate every referenced child ID recursively.
  - When Steam omits `bundle` on a generator, `DuplicateExchangeV4` verifies that the
    generator matches the game's `SteamGenerator` (`Id` and `_tagWithValue`), checks
    every local `_bundleEntries` ID, and queries Steam's live item definition list via
    `SteamAPI_ISteamInventory_GetItemDefinitionIDs` so every live Steam `type = "item"`
    carrying the target output quality tag (`cosmetics_quality:*` / `emote_quality:*`)
    must exist in `SteamItemIdReference.Inst`.
  - This preserves v1.1.31's pre-flight protection against outdated game clients missing
    newly-added server items (such as `#1536`) while letting up-to-date clients exchange
    normally.
- **Buffer-growth fix in `DefinitionProperty`**:
  - Fixed property retrieval for values `>= 256` bytes where Steam truncates and returns
    `true` with `size == capacity` (previously stalled at `257` bytes); capacity now
    doubles safely up to `65536` without calling `AllocHGlobal(0)`.
- **Coexistence (`BongoExchangeV4.dll`)**:
  - Bumped companion assembly to `BongoExchangeV4.dll` / `DuplicateExchangeV4` so it
    loads cleanly even alongside an earlier `BongoExchangeV3` receiver.

## Deliverables

- GUI: `dist/v1.2.1/bongo-gui-v1.2.1.exe`
- Console: `dist/v1.2.1/bongo-auto-v1.2.1.exe`
- Checksums: `dist/v1.2.1/SHA256SUMS.txt`

## Validation

- All **515 Python tests** (and **493 subtests**) pass (`pytest -q`).
- **31 managed V4 scenarios** (**81 assertions**) pass in `analysis/exchange-generator-20261128/ManagedHarness.exe`, covering live empty-bundle generators, missing server items (`#1536`), unreadable/failed `type`/`tags` lookups and oversized tags, recipe fallback across groups, untagged deprecated items, missing local entries, unavailable/mismatched definitions, >256-byte property truncation, and all 8 quality/group recipes.
- Offline Mono verification (`analysis/exchange-generator-20261128/verify_mono_offline.py`) passes against the shipped `mono-2.0-bdwgc.dll` runtime, including V3/V4 coexistence and JIT compilation of all 11 receiver methods.
- Packaged executables pass `python build/v1.2.1/verify_release.py` (source-vs-bytecode equivalence, `BongoMatchmaking.dll` & `BongoExchangeV4.dll` SHA-256 verification, Windows version `(1, 2, 1, 0)`, embedded icons, CLI `--version`/`--help`, and `SHA256SUMS.txt` digest match).
