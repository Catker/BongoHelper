# BongoCat Helper v1.1.28

Date: 2026-10-30. By Lvv.

The GUI status bar now shows elapsed runtime immediately before the gift count:
`runtime HH:MM:SS | gifts | chests opened`. Timing starts when the helper opens,
updates once per second, and continues across game disconnects, reconnects and
feature switches. Hours continue beyond 24. Restarting the helper resets the
counter. A monotonic clock keeps system clock changes from affecting runtime.

This release includes v1.1.27's automatic duplicate exchanges and separate,
vertically stacked general and exchange logs.

Close the previous helper before opening:

- GUI: `dist/v1.1.28/bongo-gui-v1.1.28.exe`
- Console: `dist/v1.1.28/bongo-auto-v1.1.28.exe`

The runtime indicator is a GUI feature.

Validation:

- 483 Python tests and 491 subtests pass.
- Real Tk checks cover initial display, second/minute/hour boundaries,
  durations beyond 24 hours, refresh frequency, reconnects, feature switches
  and independence from wall-clock changes.
- Both default and minimum window sizes show runtime before gifts without
  overlap; vertically split logs remain in place.
- Both packages match current source and managed companions; Windows versions,
  dependencies and console help/version pass.

Checks: `build/v1.1.28/`. Hashes: `dist/v1.1.28/SHA256SUMS.txt`.
