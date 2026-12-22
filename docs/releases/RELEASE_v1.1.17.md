# BongoCat Helper v1.1.17

Date: 2026-10-28. By Lvv.

Adds the GUI's Hunting Mode (打野模式), with random matchmaking taking priority.

## Use

Close the older helper and run `dist/v1.1.17/bongo-gui-v1.1.17.exe`.
Enable 打野模式. No teammate selection or separate teammate-gifting switch
is required.

The helper first uses the game's own random matchmaking. In each new room
it sends available normal/emote chests to current remote teammates. After
handling those slots, or confirming there are no available slots, it leaves
and joins another random room. It does not stay to wait for new chests.

The game still chooses the destination, so it can select a previous room.
Hunting takes priority over self-opening. Existing manual gifting selections
and self-opening switches apply again after Hunting Mode is disabled.

## Behavior

- Resolves and invokes the game's `LeaveLobby.Leave`,
  `LobbyIdJoin.OnDisable` (clears any typed room code), and
  `LobbyIdJoin.JoinRandomLobby`. Calls run through the existing Unity
  main-thread dispatcher.
- Allows a one-second roster stabilization interval after joining. The
  game's cached lobby chest flags can confirm an empty room without a UI
  heap scan. Unknown flags use the existing bounded UI discovery.
- Selects all current remote teammates while hunting. Each confirmed
  recipient/chest-type purchase is handled once per visit.
- Preserves the existing four-second gift interval and live chest/identity
  guards. A confirmed local Pets deduction counts as a purchase submission,
  not proof of recipient delivery.
- Continues matchmaking if prices are unavailable or no box is affordable.
  Unresponsive gift targets and advertised-but-missing UI cannot hold the
  room indefinitely. Matchmaking failures retry after fifteen seconds.
- Stopping cancels queued lobby work and submits no further hunting actions.
  An already executed game request, including asynchronous matchmaking, can
  still complete.

## Validation

Regression, package/source consistency, executable metadata, and real Tk
checks are recorded under `build/v1.1.17/`. Read-only checks against the live
game and shipped-assembly evidence are under
`analysis/random-gifting-20261028/`.

All 368 tests and 421 subtests passed. Both executables match current source
and version resources; the GUI toggle and status text passed real Tk checks
at 1120x900 and 940x650. Executable hashes are in
`dist/v1.1.17/SHA256SUMS.txt`.

The live probe resolves all three game methods and discovers both room UI
components. It sends no pipe frames, calls no game actions, spends no Pets,
and does not verify live matchmaking or recipient delivery.
