# BongoCat Helper v1.1.24

Date: 2026-10-28. By Lvv.

Fix teammate chest gifting stalling while teammate cats or their parent UI
are hidden.

The game clears a gift button's previous click flag when its UI is enabled.
Hidden parents can prevent that callback even after the next chest is
ready. The helper now recognizes a stale click flag using advertised chest
readiness and calls the game's existing Reset method on the main thread,
after checking the actual chest is available and no gift animation is
already holding its state.

Repeated attempts for the same advertised chest are suppressed until the
helper observes it becoming unavailable. Missing readiness data and UI
visibility changes do not bypass this protection. This works for normal
and emote chests and retains current-team selection and global random-room
gifting from v1.1.23.

Close the previous helper, wait for it to exit, and run
`dist/v1.1.24/bongo-gui-v1.1.24.exe`. Automatic hiding can remain enabled.
The console client is `dist/v1.1.24/bongo-auto-v1.1.24.exe`.

Validation: 449 tests and 470 subtests passed. The final live snapshot
contained 18 ready chest buttons excluded by the previous code and
recognized by the fix. All live submissions were intercepted; no paid gift
or room change was performed. Both executables pass packaged-source,
dependency and Windows version checks, CLI version/help, and the real Tk
interface check. Logs are in `build/v1.1.24/`, hashes in `dist/v1.1.24/`,
and investigation evidence in `analysis/hidden-cats-20261028/`.
