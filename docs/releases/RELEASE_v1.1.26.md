# BongoCat Helper v1.1.26

Date: 2026-10-28. By Lvv.

Fix auto-open being skipped while the random-room gifting mode
("赛博活佛") is running. Enabling auto-open during a hunt now opens
ready, affordable self chests between room operations and teammate gifts.
Each self chest request yields the next turn to room work, including when
cooldown removal keeps self chests ready continuously.

Starting a hunt now waits for a pending self chest result instead of
canceling its bookkeeping. Self purchases, teammate gifts and room actions
remain serialized, and completed purchases are counted separately.

Exit the previous helper and wait for it to close before opening:

- GUI: `dist/v1.1.26/bongo-gui-v1.1.26.exe`
- Console: `dist/v1.1.26/bongo-auto-v1.1.26.exe`

Validation: 456 tests and 489 subtests pass, no failures or skips.
Seven targeted behavioral regressions fail against v1.1.25 and pass
against this release. Package source, dependency, managed companion and
Windows version checks, console help/version and the real Tk switch
smoke check pass. No live paid purchase or room change was performed.

Evidence: `analysis/hunt-auto-open-20261028/`.
Checks: `build/v1.1.26/`. Hashes: `dist/v1.1.26/SHA256SUMS.txt`.
