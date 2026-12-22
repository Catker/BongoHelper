# BongoCat Helper v1.1.15

Date: 2026-10-26. By Lvv.

Adds a Pets balance card with an amount input and a button for a single
specified increment.

## Use

Close older helper versions, then run:

`dist/v1.1.15/bongo-gui-v1.1.15.exe`

The card shows the current local balance. Enter a positive integer and click
the add button. The result appears in the card and the activity log.

The console build is `dist/v1.1.15/bongo-auto-v1.1.15.exe`; its automation
options are unchanged. This release adds the interactive controls to the GUI.

## Behavior

- Reuses the game's existing tap pipe and AddPet path.
- Waits for current helper purchases/gifts to finish. Temporarily withholds
  new helper taps, purchases and gifts while confirming the increment, then
  resumes the existing options.
- Checks initialization and the remaining earned-counter capacity against
  2,147,483,646 before submitting.
- Sends once. Disables duplicate clicks while pending. A completed pipe write
  alone does not produce a success message.
- Confirms success from the actual earned and spendable balance changes with
  unchanged spending. Other simultaneous receipts/spending, timeout or
  connection changes produce an unconfirmed result instead of assumed success.
- Cancels queued work on disconnect. Submitted work is never replayed
  automatically after an ambiguous failure or reconnect.

The operation also increases lifetime/achievement tap statistics. It does not
grant Steam inventory chest tokens. The UI notes that Steam saving may be
delayed. No immediate or permanent server-save guarantee is made, and no extra
StoreStats calls were added.

## Validation

- Full regression suite: 324 tests and 395 subtests passed.
- New coverage includes invalid input, duplicate clicks, exact headroom,
  initialization, competing automation, pending purchases, quiet-window input,
  confirmation timeout, failed/ambiguous sends, disconnect and wallet changes.
- Actual Tk callback -> production Worker -> production TapPipe -> live game
  test submitted +37: 598,979 -> 599,016. Earned and lifetime counters also rose
  by 37; spending stayed at 689,000. Two button invocations produced one frame.
  Input 0 was subsequently rejected. The test worker detached cleanly.
- Live evidence: `build/v1.1.15/pets-runtime.json`, reproduced by
  `build/v1.1.15/verify_pets_runtime.py`. The exercise journal prevents a second
  submission from an accidental rerun.
- Packaged modules match the current source; Windows versions, dependencies,
  CLI version/help and real Tk controls were checked by
  `build/v1.1.15/verify_release.py`. Results:
  `build/v1.1.15/verification.json`.
- Default 1120x900 and minimum 940x650 layouts were inspected. The input and
  button fit, and the log retains at least 420 pixels of height.
- Package digests: `dist/v1.1.15/SHA256SUMS.txt`.

The earlier +100 investigation observed Steam upload rate limiting. This
release verifies the local increment and UI acknowledgment; it does not
establish persistence across restarting the game.
