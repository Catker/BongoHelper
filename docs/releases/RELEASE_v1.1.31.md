# BongoCat Helper v1.1.31

Date: 2026-11-24. By Lvv.

Before submitting an automatic exchange, the helper expands the possible
outputs of the selected Steam recipe and checks that the running game can
resolve each item ID. It skips recipes with missing IDs or unavailable
definitions and tries an eligible recipe when one passes the check. If no
eligible recipe passes, the exchange log explains why and the helper checks
again after 30 seconds. Other enabled automation can continue during that wait.

The prior safeguards for unresolved submissions still apply. The game can
change its item definitions between validation and submission, and a batch
already stuck in the game still requires a game restart.

Close the old helper before switching versions. Restart BongoCat when switching
from an earlier helper in the same game session so the new exchange receiver
starts with a fresh game session.

- GUI: `dist/v1.1.31/bongo-gui-v1.1.31.exe`
- Console: `dist/v1.1.31/bongo-auto-v1.1.31.exe`

Validation against Steam BuildID `26784007` covers the existing Python suite,
33 simulated managed exchange scenarios, and offline loading and compilation
of the new receiver in the shipped Mono runtime. The tests do not submit a
live Steam exchange or consume inventory.
