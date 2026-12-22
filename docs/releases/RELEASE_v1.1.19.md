# BongoCat Helper v1.1.19

Date: 2026-10-28. By Lvv.

Renames the room-gifting mode to 赛博活佛 and fixes early room departures
that can miss giftable chests.

## Use

Close the previous helper and run `dist/v1.1.19/bongo-gui-v1.1.19.exe`.
Enable 赛博活佛 to join random rooms and gift to current teammates.

## Changes

- Updates the switch, enable/disable messages, and worker log prefix.
- Always discovers room buttons, including when Steam's cached member flags
  report every chest unavailable.
- Prioritizes ready slots. Other unclicked slots receive a guarded check
  against the game's actual chest state on the Unity main thread.
  Unavailable checks do not count as gifts or purchases.
- Waits for the complete discovery scan before concluding that the room
  has no remaining candidates. This also applies after sending some gifts,
  and when the first discovered slot cannot currently be paid for.
- After an apparently empty completed scan, waits two seconds, refreshes
  the roster, and performs another discovery pass before leaving. Late
  member rows and newly created buttons can still be handled.
- Bounds retries when a ready flag remains true but the game cannot use the
  slot. Successful purchases remain deduplicated by teammate and chest type.

Chest prices continue to come from the game's existing fixed prices.
An unaffordable slot means the current Pets balance cannot cover that price.
The four-second interval between invoked gifts still applies.

## Validation

All 384 tests and 444 subtests passed. Added regressions cover false empty
flags, false slot readiness, readiness priority, guarded unavailable slots,
stale true flags, partial scans after purchases, partial scans with
unaffordable or unpriced first slots, delayed buttons, and delayed rosters.

Package/source consistency, Windows version resources, CLI help/version,
and real Tk checks for the new name, log messages, status, and both window
sizes are recorded under `build/v1.1.19/`. Executable hashes are in
`dist/v1.1.19/SHA256SUMS.txt`.

These checks do not join live rooms or spend Pets. Live matchmaking and
recipient delivery have not been verified for this release.
