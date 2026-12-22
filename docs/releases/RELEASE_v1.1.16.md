# BongoCat Helper v1.1.16

Date: 2026-10-26. By Lvv.

Fixes empty teammate chest slots holding up gifts to teammates whose chests
are ready.

## Use

Close the older helper, run `dist/v1.1.16/bongo-gui-v1.1.16.exe`, select the
current teammates, and enable teammate gifting.

The console build is `dist/v1.1.16/bongo-auto-v1.1.16.exe`.

## Change

Previously, every unclicked teammate chest slot entered the gift queue,
including unavailable slots. The game-side guard rejected empty slots, but
each rejection still started the four-second interval between gifts.
Large selections could leave an available chest waiting behind many empty
attempts.

The helper now reads `chest_ready` and `emote_chest_ready` from Steam's cached
lobby data before scheduling. Known empty slots are skipped. The result is
refreshed at most once per second for an unchanged set of lobby/member/type
keys. New keys are queried immediately; results from another lobby or member
are never reused.

The existing Unity main-thread guard still rechecks the actual chest object
when consuming a request. An unavailable chest at execution time no longer
starts the global four-second gift interval. Per-target retry backoff remains.
Successful submissions and attempted purchases retain their interval.

Missing, malformed, or unavailable lobby values remain unknown and fall back
to the existing execution guard. Query failures cannot make a stale negative
result stick. Timed-out native queries retain their pages until completion
and block another query from the same reader while pending.

## Validation

- All 336 regression tests and 416 subtests passed. Test output and package
  checks are recorded under `build/v1.1.16/`.
- Coverage includes mixed ready/unready candidates, selection boundaries,
  readiness recovery, execution-time races, both chest types, changed lobby
  identity, invalid native results, bounded copies, and timeout recovery.
- Live production discovery and scheduling observed 15 teammates and 30
  chest slots, skipped 29 unavailable slots, and selected the one ready
  candidate. Every gift submission was intercepted; this exercise did not
  send taps, spend Pets, or confirm recipient delivery.
- Runtime evidence and a mock scheduling comparison are in
  `analysis/gift-stall-20261026/`.
- Both executables were checked against current source and Windows version
  resources; CLI version/help and real Tk controls were verified.
- Package hashes are in `dist/v1.1.16/SHA256SUMS.txt`.
