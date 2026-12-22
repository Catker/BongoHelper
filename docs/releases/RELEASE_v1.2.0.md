# BongoCat Helper v1.2.0

Date: 2026-11-27. By Lvv.

Full product UI and UX overhaul focused on clarity, zero jargon, and minimal clicks.

## Highlights

- **Single-screen, zero-scroll default layout (`1100×840`)**:
  - Unified compact header bar combining title, version badge, live connection status, and session counters (`开箱` / `送箱` / `合成` / 运行时长).
  - Reorganized controls into 4 clear functional cards: **Pets & 2-Column Chests**, **自动点击（速度滑块 + 仿真节奏合并归组）**, **开箱与合成**, and **队友互助（帮队友开箱 + 赛博活佛）**.
  - Fits cleanly above the fold at `1100×840` (100% scaling) in idle, active, and recovery-banner states; sleek auto-hiding dark scrollbars appear when resized down (down to `920×620`, verified without toolbar clipping at 100% and 125% display scaling).
- **Simplified operations & keyboard accessibility**:
  - Added 1-click Pets quick-fill presets (`1万` / `10万` / `100万`) next to the amount input.
  - Added an inline atomic 1-click `全队自动` toggle right next to `选人` on the main panel — no popup needed for whole-room gifting.
  - Entire toggle rows are clickable with smooth hover states; switches and the speed slider support Tab focus, visual focus rings, and Space/Enter/Arrow keys; the teammate picker preserves checkbox focus across selection updates.
  - Replaced split half-height logs with a unified tabbed log panel (`运行日志` / `合成日志` with live count & severity-accurate unread dot), `跟随` / `复制` (with `已复制` feedback) / `清空` / 1-click `目录` button.
- **Plain Chinese copy & interlock polish**:
  - Removed redundant instructions, disclaimers, and log-panel footers; replaced technical/obscure wording with concise Chinese.
  - During an exchange recovery pause, cooldown pinning is paused (while cooldown restoration remains available) and Pets top-ups are cleanly disabled/rejected instead of hanging.
  - Pets top-ups wait for any in-flight room dispatcher action to complete before sending.
- **Native Windows dark polish & custom icon**:
  - Native Windows 10/11 dark title bar (`DWMWA_USE_IMMERSIVE_DARK_MODE` + matched caption color) on both main window and teammate picker, with clean timer/animation teardown on close.
  - Bespoke multi-resolution BongoCat squircle icon (`16px`–`256px` `.ico` + `24px` header badge) embedded as the Windows executable icon for both EXEs, window/taskbar icon, and in-app brand badge, alongside dark custom slider/scrollbar widgets.

## Deliverables

- GUI: `dist/v1.2.0/bongo-gui-v1.2.0.exe`
- Console: `dist/v1.2.0/bongo-auto-v1.2.0.exe`
- Checksums: `dist/v1.2.0/SHA256SUMS.txt`

## Validation

- All **515 Python tests** (and **493 subtests**) pass (`pytest -q`).
- Live Tk probes pass: `ToggleSwitch` animation/teardown without background errors, `RateSlider` snapping and arrow keys, `DarkScrollbar` auto-hide, picker focus retention, Tab focus auto-scrolling in `920×620`, zero overflow at `1100×840` (idle/active/recovery), and zero toolbar clipping at `920×620` under 125% scaling.
- Offline Tk screenshots verified under `build/v1.2.0/` using real worker event sequences (no worker thread or game process accessed):
  - `build/v1.2.0/ui_idle_1100x840.png`
  - `build/v1.2.0/ui_active_1100x840.png`
  - `build/v1.2.0/ui_recovery_1100x840.png`
  - `build/v1.2.0/ui_min_920x620.png`
  - `build/v1.2.0/ui_picker.png`
- Both packaged executables pass read-only `python build/v1.2.0/verify_release.py` checking source-vs-bytecode equivalence, companion DLL (`BongoMatchmaking.dll`, `BongoExchangeV3.dll`) SHA-256 hashes, Windows version resource `(1, 2, 0, 0)`, CLI `--version`/`--help`, published `dist/v1.2.0/SHA256SUMS.txt` digest matching, and `build/v1.2.0/verification.json` consistency.
