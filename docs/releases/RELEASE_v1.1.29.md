# BongoCat Helper v1.1.29

Date: 2026-10-30. By Lvv.

Automatic exchange success messages now mark each output as new or duplicate.
The exchange receiver records whether that item was owned before the exchange,
using its existing pre-submission inventory snapshot. The marker is retained
in the native receipt so reconnecting can recover the result and the worker
still counts each confirmed exchange once.

The top status bar also shows the total number of items synthesized during
this helper run. New and duplicate outputs both add to the same total; pending,
failed and uncertain attempts do not. Reconnecting preserves the total and
restarting the helper resets it.

New means the helper observed no copies before this exchange. Duplicate means
at least one copy was already held. This follows the game's inventory-based
new/duplicate distinction; it does not claim to track lifetime acquisition
history for items that were sold, traded or removed.

The V2 exchange companion has a distinct assembly and receiver identity so a
previously loaded V1 receiver cannot supply an incompatible progress snapshot.
Existing native busy, inventory readiness and manual-selection guards apply.

Close the previous helper before opening:

- GUI: `dist/v1.1.29/bongo-gui-v1.1.29.exe`
- Console: `dist/v1.1.29/bongo-auto-v1.1.29.exe`

The output markers are a GUI feature. This release also includes the runtime
indicator and vertically split general/exchange logs.

Validation:

- 491 Python tests and 493 subtests pass, including new/duplicate markers,
  shared totals, restart baselines, reconnect deduplication and unconfirmed
  results.
- Production exchange code passes 28 simulated native-flow scenarios and
  79 assertions, including consecutive new and duplicate outputs.
- The production DLL loads and initializes in the installed game's Mono
  runtime offline, with a separate receiver alongside a loaded V1 companion.
- Real Tk checks cover the new counter, both output markers, reconnects,
  feature switches and status-bar geometry at default and minimum sizes.
- Both packages match current source and companion DLLs; Windows versions,
  dependencies and console help/version checks pass.

Evidence: `analysis/exchange-output-20261030/`.
Checks: `build/v1.1.29/`. Hashes: `dist/v1.1.29/SHA256SUMS.txt`.
