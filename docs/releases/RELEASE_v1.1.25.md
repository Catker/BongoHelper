# BongoCat Helper v1.1.25

Date: 2026-10-28. By Lvv.

Fix another hidden-teammate gifting path left in v1.1.24: a cat hidden
from initial room entry can have chest slots whose first initialization
has not run. Checking their old inactive state can make a ready slot look
unavailable, until the user shows teammates.

Before checking a slot, the helper now calls the game's existing chest
state synchronization method on the game main thread. It then validates
the live objects, animation freeze and chest availability, and uses the
existing click-latch recovery and duplicate-purchase protection. Automatic
cat hiding can stay enabled.

Random-room gifting also distinguishes advertised-ready slots rejected
by the game check from an empty room. Completed empty scans still leave
immediately. Global matchmaking from v1.1.23 remains included.

Exit the previous helper and wait for it to close before opening:

- GUI: `dist/v1.1.25/bongo-gui-v1.1.25.exe`
- Console: `dist/v1.1.25/bongo-auto-v1.1.25.exe`

Validation: 451 tests and 489 subtests pass, with no failures or skips.
The same hidden-slot dispatcher regression fails against v1.1.24 and
passes against this release. Both executables pass source, dependency,
managed companion and Windows version checks; the console help/version
and real Tk interface checks pass.

Runtime metadata resolution was checked against the running game.
The dispatch regression uses real assembly generation with mocked game
calls; no paid live gift or setting/room change was performed. A real
purchase with teammates hidden from initial entry is not yet verified.

Evidence: `analysis/hidden-room-20261028/`.
Checks: `build/v1.1.25/`. Hashes: `dist/v1.1.25/SHA256SUMS.txt`.
