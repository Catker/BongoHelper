# BongoCat Helper v1.1.30

Date: 2026-11-08. By Lvv.

The GUI now identifies prolonged automatic exchange waits instead of remaining
silently connected while all other automation is paused.

After two minutes without a result, the helper disables automatic exchange,
shows a persistent red status and recovery instructions, and writes a reminder
to both log panels once per minute. An uncertain receipt while the game's
exchange is still busy raises the warning immediately.

The original batch remains reserved and is never automatically submitted again.
Late results are reconciled and counted once. Once the native batch ends or the
game restarts, the warning clears and the other enabled features continue.
Automatic exchange stays disabled until the user checks the inventory and
enables it again.

Reconnecting retains the unresolved batch even when every feature switch is
off, and reconnecting to the same receiver retains its waiting duration.

This handles the helper side of the November 7 incident. The old game threw
`KeyNotFoundException` for item ID 1536 in its exchange result callback and never
finished its native exchange. If the game is still stuck in that state, exit it,
let Steam update it and start it again. The helper does not clear private native
busy flags or restart the game automatically.

Both GUI log streams are now saved with complete dates to:

`%LOCALAPPDATA%\BongoHelper\logs\bongo-gui.log`

The file rotates at 2 MiB with three backups, independently of the visible
1,000-line history. An unwritable log directory does not prevent startup.

Close the old helper before opening:

- GUI: `dist/v1.1.30/bongo-gui-v1.1.30.exe`
- Console: `dist/v1.1.30/bongo-auto-v1.1.30.exe`

The recovery changes apply to the GUI automatic exchange feature. The console
client receives the shared version update.

Validation:

- All 505 Python tests pass.
- New regressions cover the two-minute boundary, minute reminders, the original
  28-hour wait, late success and deduplication, unreadable receipts, a hung
  dispatcher, uncertain native busy states, switch changes, reconnecting with
  switches off, and restarting the game.
- Runtime log tests cover Unicode, original event times, persistence, bounded
  rotation and an unwritable directory.
- Actual Tk layout checks pass at 1120×900 and 940×650, including the warning
  banner, status, recovery and disconnection. These checks start no worker and
  access no game process.
- Both packaged executables contain code matching the final source, current
  companion DLLs, correct Windows version resources and required dependencies.
  Console `--version` and `--help` checks pass.

Evidence: `analysis/disconnect-20261108/`.
Checks and screenshots: `build/v1.1.30/`.
Hashes: `dist/v1.1.30/SHA256SUMS.txt`.
