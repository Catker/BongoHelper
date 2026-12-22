# BongoCat Helper v1.1.20

Date: 2026-10-28. By Lvv.

Fixes premature departures in the random room gifting mode and adds automatic
whole-team selection to ordinary teammate gifting.

## Use

Close the previous helper and run `dist/v1.1.20/bongo-gui-v1.1.20.exe`.

In the teammate picker, enable "全队自动送箱" to enable ordinary teammate gifting
for everyone currently in the team and automatically include new teammates.
The main "帮队友开箱" switch can pause this feature. Turning whole-team selection
off restores the previous manual selection. The setting stays enabled across
room changes and game reconnections during this helper session.

## Changes

- Random room gifting now waits for the game's `InitialSpawnDone` condition,
  which waits for the current lobby's teammate instances to finish loading.
  The roster must also stay unchanged for three seconds.
- Empty-room decisions wait for at least ten seconds of chest-state
  observation after loading. Unknown member chest states get up to thirty
  seconds with repeated scans. Loading has a sixty-second timeout with a
  distinct log message.
- Changed chest flags reset earlier unavailable checks so late ready states
  can be handled. The existing final discovery pass still runs before an
  empty room is left.
- Logs distinguish checking chest slots from sending a gift and report the
  actual number of paid gifts in each room.
- Ordinary gifting can automatically select the whole team and enroll newly
  joined teammates. This mode does not invoke room joining or leaving.
- The picker synchronizes the new switch and disables manual selection
  controls while whole-team selection is active.

## Validation

Regression coverage includes stable but incomplete rosters, the game's loading
flag, delayed chest flags, unknown chest data, load timeout, local purchase
counting, automatic enrollment, departures, reconnections, restoring manual
selection, and the gifting master switch.

All 402 tests and 447 subtests passed. Real Tk checks cover the picker at
440x470 and 360x310, enrollment while the picker is open, reopening the picker,
restoring manual selection, and synchronizing the main gifting switch.
Both packaged executables match the current source and Windows version.
Test output and package/UI verification are stored in `build/v1.1.20/`.
Passive runtime evidence and pre-change sources are stored in
`analysis/hunt-loading-20261028/`. The capture submits no game actions.
It observed a thirteen-teammate room whose twenty-six Steam chest flags and
actual chest objects were all unavailable; it does not establish the state of
all the rooms in the reported log.

Live paid gifting and recipient delivery have not been verified by this release
check. Executable hashes are stored in `dist/v1.1.20/SHA256SUMS.txt`.
