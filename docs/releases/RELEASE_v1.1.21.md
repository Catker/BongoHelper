# BongoCat Helper v1.1.21

Date: 2026-10-28. By Lvv.

Fixes random room gifting getting stuck in loading, scanning and final
rechecks when teammates repeatedly enter or leave the same room.

## Use

Close the previous helper and run `dist/v1.1.21/bongo-gui-v1.1.21.exe`.

## Changes

- Initial loading has a sixty-second budget measured from room entry.
  Roster changes cannot restart this budget.
- Once chest scanning begins, forty-five seconds without a confirmed paid
  gift triggers departure. Only a confirmed paid gift restarts this budget.
  Roster changes, chest flags, unsuccessful guard checks, incomplete scans
  and roster-read errors cannot keep the room open indefinitely.
- Pending gift requests finish or time out before departure is considered.
- Roster changes preserve the first chest-observation timestamp and the
  final-recheck marker. Normal delayed-button discovery still runs.
- Chest flags becoming ready clear retry suppression for their own slots.
  Changes for other teammates no longer repeat every unavailable guard.
- Timeout logs report the actual paid gift count without claiming that an
  unfinished scan completed.

## Validation

All 412 tests and 447 subtests passed, including ten new regressions. Coverage
includes a simulated room alternating between thirteen and fourteen teammates
after two paid gifts, initial loading churn, flag churn, unfinished scans,
roster-read errors, observation and recheck preservation, selective guard
retries, pending gift completion across the deadline, and room transitions.

Both executables were built and their packaged code was compared with current
source. Windows versions, packaged dependencies, and CLI version/help passed.
Logs and verification are in `build/v1.1.21/`. Hashes are in
`dist/v1.1.21/SHA256SUMS.txt`. Pre-change sources are in
`analysis/hunt-recheck-20261028/before/`.

Validation did not connect to the game or perform live paid gifting.
