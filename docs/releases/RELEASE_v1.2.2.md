# BongoCat Helper v1.2.2

Date: 2026-11-30. By Lvv.

Adds an optional automatic Pets top-up for Cyber Buddha (`赛博活佛`) mode when balance is too low to gift chests in the current room.

## Highlights

- **Cyber Buddha automatic Pets top-up (`Pets 不足自动补`)**:
  - Added an opt-in compact sub-toggle bar directly below `赛博活佛` (off by default).
  - Reuses the top Pets top-up amount input and `1万` / `10万` / `100万` presets (`100,000` by default). Turning the sub-toggle on validates the input immediately; subsequent edits or preset clicks synchronize automatically.
  - When `赛博活佛` encounters unaffordable giftable chests in a room after scan completion, it queues a serialized top-up through the existing quiet-window and exact-delta confirmation path, stays in the current room, yields the immediate turn to room gifting, and continues sending chests once confirmed.
  - If the configured amount is smaller than the room's chest shortfall, one top-up covers the shortfall directly; near the game's int32 `PETS_LIMIT`, remaining capacity is clamped when still enough to afford a chest.
- **Safety interlocks**:
  - Preserves the at-most-once Pets guarantee: any unconfirmed (`unknown`) outcome or exhausted `PETS_LIMIT` automatically disables `Pets 不足自动补` and syncs the UI switch back off without retrying.
  - Transient rejections (queue timeout, uninitialized wallet, exchange busy, or pre-submission disconnect) never double-send and keep the toggle enabled with bounded backoff; turning off `赛博活佛` or `Pets 不足自动补` while queued cancels cleanly before sending.
  - Per-room streak protection prevents repeated top-ups without gifting progress; invalid top input skips auto-top-up without sending a stale value.
- **Layout polish**:
  - Styled `Pets 不足自动补` as a single-line inset bar matching the teammate summary bar above it; keeps the default `1100×840` control column above the fold with zero scrollbar in idle and active states (including visible Pets confirmation, chest history, exchange status, and hunt status).

## Deliverables

- GUI: `dist/v1.2.2/bongo-gui-v1.2.2.exe`
- Console: `dist/v1.2.2/bongo-auto-v1.2.2.exe`
- Checksums: `dist/v1.2.2/SHA256SUMS.txt`

## Validation

- All **540 Python tests** (and **503 subtests**) pass (`pytest -q`), including 24 new `HuntAutoPetsTests` and 1 `Bridge.teammate_ids` engine test covering happy-path top-up & gifting, custom/small/mixed-price amounts, live shortfall recalculation on balance drops and partial recipient departures, IDs-only roster validation without Steam name or chest-flag I/O, fresh monotonic timing across queue/quiet/confirm deadlines, multi-top-up rooms, anti-loop streak guard, self-open turn reservation across gifting cooldowns and `invoked=0` guard rejections, `PETS_LIMIT` clamping/disablement, all `unknown` failure modes (both hunt and manual Pets requests), transient rejections, atomic cancellation on disable/edit/balance-recovery/room-or-target-departure while queued, invalid input handling, partial scan deferral, and UI toggle/amount synchronization.
- Offline Tk layout and screenshot verification at `1100×840` confirms zero vertical overflow (`req=656` idle, `req=739` active, `req=764` active with Pets confirmation vs `view=772`) and live `StringVar` trace synchronization (no worker thread or game process accessed).
- Packaged executables pass `python build/v1.2.2/verify_release.py` (source-vs-bytecode equivalence, `BongoMatchmaking.dll` & `BongoExchangeV4.dll` SHA-256 verification, Windows version `(1, 2, 2, 0)`, embedded icons, CLI `--version`/`--help`, and `SHA256SUMS.txt` digest match).
