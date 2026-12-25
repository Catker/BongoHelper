# BongoCat Helper v1.4.1

Date: 2026-12-25. By Lvv.

Fixes room chat member join/leave attribution & missing room names (`BongoChatV2.dll`) and adds a post-gift leave dwell in **赛博活佛** to prevent the 2026-12-22 BongoCat `IsAMember` lobby-chat filter from dropping the last gift sent before leaving a room.

## What's Fixed & Improved

- **Room Chat Companion Upgrade (`BongoChatV2.dll` / `BongoHelper.RoomChatV2`)**:
  - Subscribes to `SteamTools.Events.OnLobbyChatUpdate` to capture other players entering, leaving, disconnecting, being kicked, or being banned from the current room with Steam display names (preferring friend nicknames, caching member names per lobby so departures keep names).
  - Subscribes to `SteamTools.Events.OnLobbyDataUpdate` and calls `SteamMatchmaking.RequestLobbyData` when `LOBBY_NAME` is not yet synced at join/create time, caching the real room name for both leave banners and in-place backfill of earlier `房间 #xxxxxx` enter banners.
  - Subscribes to `SteamTools.Events.OnPersonaStateChange` and requests persona info (`RequestUserInformation(..., true)`) for newly joined strangers whose Steam name is not yet cached locally, backfilling `玩家(xxxxxx)` in place once resolved.
  - Increments assembly & class version (`BongoChat.dll` / `RoomChatV1` → `BongoChatV2.dll` / `RoomChatV2`) to avoid Mono AppDomain hot-load cache conflicts against an already-running game.
- **Chat Panel Clarity & Member Event Toggle (`tools/bongo_chat.py`, `tools/bongo_gui.py`)**:
  - Clarifies self room-switch banners as `─── 你已进入房间：{房名} ───` / `─── 你已离开房间：{房名} ───` to distinguish them from member events (`Alice 进入了房间` / `Bob 离开了房间` / `断线离开` / `被移出` / `被封禁移出`).
  - Adds a **成员进出：开 / 关** toggle button on the Chat tab (default ON) that immediately re-renders the view and filters both exports and `bongo-chat.log` writes; member join/leave events never increment unread badges and remain silenced during Cyber-Buddha room hopping.
  - Supports in-place backfill for delayed room names and member names in both the live Tk chat view and in-memory export records.
- **Cyber-Buddha Post-Gift Delivery Dwell (`tools/bongo_gui.py`)**:
  - Adds a 3.0-second post-gift dwell (`HUNT_LEAVE_DWELL`) after the last paid gift in a room before dispatching `LeaveLobby`, avoiding the race where `LeaveLobby` outruns the Channel 4 gift packet and causes 2026-12-22 BongoCat's new `msg.lobby.IsAMember(msg.sender)` check (or `SendGiftAnimationFrom` member lookup) to drop the gift after Pets were already deducted. Empty rooms with 0 gifts sent still leave immediately.

## Deliverables

- GUI: `dist/v1.4.1/bongo-gui-v1.4.1.exe`
- Console: `dist/v1.4.1/bongo-auto-v1.4.1.exe`
- Checksums: `dist/v1.4.1/SHA256SUMS.txt`

## Validation

- All **601 Python tests** (and **513 subtests**) pass (`pytest -q`), including expanded chat codec/backfill/toggle tests in `tools/test_chat.py` and post-gift leave dwell regression checks in `tools/test_worker.py`.
- Offline Mono verification against BongoCat's shipped `mono-2.0-bdwgc.dll` confirms `BongoChatV2.dll` resolves all 7 fields and JIT-compiles all 28 methods on `RoomChatV2`.
- Live in-room verification against running 2026-12-22 `BongoCat.exe` confirms `BongoChatV2` captures enter/leave room names and teammate gifting completes end-to-end (`done=1, ready=1, invoked=1, accepted=1, exception=0`, `-1,000 Pets`).
- Packaged executables pass `python build/v1.4.1/verify_release.py` (source-vs-bytecode equivalence across 15 CLI / 17 GUI modules, companion DLL & C# source SHA-256 verification for all 6 managed companions including `BongoChatV2.dll`, Windows version `(1, 4, 1, 0)`, embedded icons, CLI `--version`/`--help`, and `SHA256SUMS.txt` digest match).
