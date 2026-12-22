# BongoCat Helper v1.1.18

Date: 2026-10-28. By Lvv.

Fixes Hunting Mode accepting invalid room UI objects while preparing a random
join. This defect can produce the v1.1.17 sequence "preparing random join",
"game could not complete room action", and a fifteen-second retry.

## Use

Close the older helper and run dist/v1.1.18/bongo-gui-v1.1.18.exe, then enable
Hunting Mode again.

## Changes

- Checks the class and native lifetime of the room component's five button
  and input references, including when reusing a cached component.
- Rejects stale heap headers and invalid native-pointer alignment. Rediscovery
  skips false positives and continues to the initialized game UI.
- Clears room-component discovery after a failed dispatched action, so a
  fifteen-second retry does not keep selecting the same cached bad object.
- Identifies the failed room action and includes its exception pointer in the
  log.

## Validation

All 374 tests and 444 subtests passed. Both executables match current source
and Windows version resources. Packaged dependencies, CLI help/version, and
real Tk toggle/layout checks passed.

Live component discovery took 4.453 seconds and rejected the previously
selected invalid object. This check performs metadata resolution and object
discovery only; it does not submit matchmaking requests or purchase chests.
Successful live matchmaking and recipient delivery remain unverified.

Diagnosis: analysis/hunt-reset-20261028/REPORT.md.
Build and package checks: build/v1.1.18/.
Executable checksums: dist/v1.1.18/SHA256SUMS.txt.
