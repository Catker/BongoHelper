# BongoCat Helper v1.1.27

Date: 2026-10-30. By Lvv.

The GUI adds automatic duplicate exchanges and splits the right-hand log area
into two vertically stacked, independently scrollable panels. General activity
stays in the upper panel; exchange preparation, results, item names and failures
appear in the lower panel. Each panel has its own clear, copy and follow controls
and retains the most recent 1,000 records. The divider is draggable.

Automatic exchange is disabled initially. When enabled, it keeps one of each
item definition, respects the game's favorite and event-item settings, and
uses ten eligible items of one quality and group per request. Cosmetics and
emotes/themes are handled separately. The game performs slot placement, the
Steam exchange, popups, auto-equip and achievement updates through its normal
methods on Unity's main thread. Outputs are random and may already be owned.

The helper waits for each native operation and verifies both the selected
input quantities and a next-quality output before counting success. New
exchanges are serialized with chest purchases, gifting, Pets additions and
room actions. Existing manual selections are preserved. Failed or uncertain
results stop automatic exchanges; an uncertain result with native work still
running continues to block other helper actions until that work finishes.
The native watcher can complete an already submitted batch after the helper
detaches and restores UI state that the automation still owns.

Close the previous helper before opening:

- GUI: `dist/v1.1.27/bongo-gui-v1.1.27.exe`
- Console: `dist/v1.1.27/bongo-auto-v1.1.27.exe`

The exchange switch and split logs are GUI features. Console behavior remains
the same.

Validation:

- 483 Python tests and 491 subtests pass.
- Production C# exchange code passes 26 simulated native-flow scenarios and
  67 assertions.
- The companion loads, initializes a pinned receiver and JIT-compiles its
  relevant methods in the game's shipped Mono runtime in an offline process.
- Real Tk controls pass vertical-layout, minimum-size, independent routing,
  bounded history, scroll preservation, clear, copy and follow checks.
- The receiver loads in the running game and resolves its Run method without
  installing a dispatcher, opening the pipe, changing UI or submitting an
  inventory request.
- Both packages match current source and both managed companions; Windows
  versions, dependencies and console help/version pass.

No live item-consuming exchange was submitted during verification.

Evidence: `analysis/auto-exchange-implementation-20261030/`.
Checks: `build/v1.1.27/`. Hashes: `dist/v1.1.27/SHA256SUMS.txt`.
