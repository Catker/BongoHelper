# BongoCat Helper v1.2.3

Date: 2026-12-02. By Lvv.

Adds the **花式摆阵** (Creative Cat Formations & Custom Text Dot-Matrix) card to the GUI control panel, with static one-click arrangement, automatic roster-change reflow, VIP MainCat placement, and one-click undo.

## Highlights

- **9 creative formations (`tools/managed/BongoArrange.cs` -> `BongoArrange.dll`)**:
  - `♥ 爱心`, `猫头轮廓`, `★ 五角星`, `◎ 众星捧月` (auto-splits into dual concentric rings in large lobbies), `彩虹拱门`, `▲ 金字塔`, `螺旋阵`, `波浪阵`, plus custom **`Aa 摆字`**.
  - Parametric & polygonal shapes use screen-space arc-length uniform resampling so cats distribute evenly with zero corner clumping; center-focused shapes automatically mirror left/right facing toward the center.
- **Custom text dot-matrix (`Aa 摆字`, `tools/bongo_arrange.py`)**:
  - Built-in minimalist vector stroke font for ASCII letters (`A-Z`), digits (`0-9`), and symbols (`! ? + - . : / ♥ ★` etc.), plus Windows GDI monochrome rasterization + Zhang-Suen centerline thinning for Chinese / Unicode characters (up to 12 chars, with `CAT` / `666` / `♥` / `猫` quick-pick chips).
- **Dynamic reflow on room member changes (`变动重排`, default ON)**:
  - Runs a lightweight static Unity coroutine (`WaitForSeconds(0.4f)` with `0.5s` burst debounce) inside `CatArrangerV1` that re-applies the active formation only when visible members or screen bounds change—zero continuous rendering overhead, zero extra pipe taps, and cleanly halted on toggle-off, undo, or helper exit (`Bridge.close()` writes `AutoReflow = 0` directly to the pinned field).
- **VIP MainCat placement (`含主猫`), 3 size presets (`紧凑` / `适中` / `铺满`), & one-click `撤销`**:
  - Enabling `含主猫` seats `MainCat` at each formation's centerpiece (heart belly, cat nose, star/ring/spiral center, under-arch center, pyramid apex).
  - Full pre-arrange snapshot of position, rotation, and flip state enables exact restoration via `撤销`; syncs `CatSpawnManager._slots`, `SavedSlots`, `CatDepthSorter`, and wakes `OnDemandRenderHelper` so unfocused desktops update immediately.
- **GUI polish**:
  - Added Card 5 (`花式摆阵`) as a collapsible master toggle (default OFF so the idle panel stays compact at `req_h=714 <= view_h=812` with zero scrollbar); toggling it ON reveals all formation/text/size/action settings and smoothly scrolls the card into view, while toggling it OFF hides the settings and pauses background auto-reflow without sending extra taps.

## Deliverables

- GUI: `dist/v1.2.3/bongo-gui-v1.2.3.exe`
- Console: `dist/v1.2.3/bongo-auto-v1.2.3.exe`
- Checksums: `dist/v1.2.3/SHA256SUMS.txt`

## Validation

- All **564 Python tests** (and **513 subtests**) pass (`pytest -q`), including 24 new tests in `tools/test_arrange.py` covering vector & GDI CJK/supplementary-Unicode text rasterization, pinned struct/template writes, atomic snapshot verification, dispatcher serialization, Pets quiet-window isolation, direct auto-reflow stop, housekeeping expiry/stop during exchange, active-call timeout guard, `SyncAuto` race safety, coroutine reflow notifications, master-switch pause/resume & real-Tk collapsible visibility, undo, and GUI card controls.
- C# geometry verifier tested all geometric patterns across `N = 1..250` and all 3 sizes (`compact` / `normal` / `full`) plus centered pyramid apex (`N = 1..30`) with zero out-of-bounds or NaN outputs.
- Packaged executables pass `python build/v1.2.3/verify_release.py` (source-vs-bytecode equivalence including `bongo_arrange`, companion DLL & C# source SHA-256 verification for `BongoMatchmaking.dll`, `BongoExchangeV4.dll`, and `BongoArrange.dll`, Windows version `(1, 2, 3, 0)`, embedded icons, CLI `--version`/`--help`, and `SHA256SUMS.txt` digest match).
