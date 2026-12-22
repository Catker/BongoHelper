# BongoCat Helper v1.1.22

Date: 2026-10-28. By Lvv.

Random room gifting now leaves as soon as its first complete scan has no
remaining gift candidates. It no longer performs a final recheck, waits ten
seconds for observation, or waits for missing chest metadata or UI buttons
after a completed scan.

Initial game loading and the full first scan still complete before an empty
result is used. After initial loading, roster changes do not repeat the
three-second settling wait. A chest rejected by the game's availability guard
is skipped without retrying stale ready flags. Submitted gifts finish or time
out before departure. Existing loading and idle limits remain in place.

Close the previous helper and run `dist/v1.1.22/bongo-gui-v1.1.22.exe`.

Validation: 412 tests and 447 subtests passed. Both executables were checked
against source, Windows version resources and required dependencies. Logs
are in `build/v1.1.22/`, with executable hashes in `dist/v1.1.22/SHA256SUMS.txt`.
Validation did not connect to the game or perform live gifting.
