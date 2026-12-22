# BongoCat Helper v1.1.23

Date: 2026-10-28. By Lvv.

Random-room gifting now uses independent global matchmaking instead of the
game's nearby-first random-room button.

Close the old helper and run `dist/v1.1.23/bongo-gui-v1.1.23.exe`. Enable the
existing room-gifting switch. The managed companion is bundled in the executable;
no installation or changes to game files are required.

## Selection behavior

- Request worldwide, joinable rooms with an available slot, up to 250 results.
  Exclude empty, full, explicitly closed, invalid and duplicate room IDs.
- Shuffle candidates using the operating system's random source. Prefer rooms
  never visited in this helper session.
- Avoid visited rooms for ten minutes and unsuccessful targets for two minutes.
  When revisiting becomes eligible, choose the least recently visited room.
- Reuse remaining candidates for at most sixty seconds. Refresh exhausted or
  stale lists; wait fifteen seconds when no eligible room is available.
- Keep visit history when the switch is disabled or the game reconnects.
  History belongs to this running helper and resets when the helper exits.
- Report candidate and skipped counts in the status/log stream.

The existing per-room loading, chest scan, gift confirmation and departure
behavior remains in effect. Pending search cancellation ignores late callbacks.
Queued room operations are canceled before search cleanup.

## Verification

- 444 Python tests and 453 subtests passed.
- Managed callback harness: 21 scenarios and 55 assertions passed, including
  concurrent cancellation and Steamworks dispatcher lock ordering.
- The production DLL loaded in the game's shipped Mono runtime in a separate
  offline process. Initialization, pinned receiver/results, assembly-name lookup,
  action-method JIT compilation and cancellation passed.
- A subsequent live probe loaded the companion in the running game, resolved
  all three action methods and discovered the room UI. It installed no dispatcher,
  submitted no search/join/gift and observed the same room ID before and after.
- Both executables were checked against source, bundled companion bytes and
  build provenance, Windows versions and required dependencies. CLI help/version
  and real Tk switch/status checks passed.

Logs and package checks are in `build/v1.1.23/`. Executable hashes are in
`dist/v1.1.23/SHA256SUMS.txt`. Implementation evidence and the pre-change sources
are in `analysis/random-matchmaking-20261028/`.

No online room search, live room entry or paid gifting was performed during
verification. The returned Steam candidate list is bounded and shared with game
UI searches; this does not promise visibility of every online room. Avoid
manually starting a separate room search while automatic room hunting is active.
