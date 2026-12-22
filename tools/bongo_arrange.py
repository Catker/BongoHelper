"""Managed cat-formation bridge and vector/GDI text-to-points generator.
By Lvv
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import math
import struct
import sys

from bongo_matchmaking import ManagedMatchmaking

IDLE, SUCCESS, EMPTY, BLOCKED, FAILED = range(5)

PATTERN_HEART = 0
PATTERN_CAT_FACE = 1
PATTERN_STAR = 2
PATTERN_RING = 3
PATTERN_ARCH = 4
PATTERN_PYRAMID = 5
PATTERN_SPIRAL = 6
PATTERN_WAVE = 7
PATTERN_TEXT = 8

PATTERNS = (
    (PATTERN_HEART, "heart", "♥ 爱心"),
    (PATTERN_CAT_FACE, "cat_face", "猫头轮廓"),
    (PATTERN_STAR, "star", "★ 五角星"),
    (PATTERN_RING, "ring", "◎ 众星捧月"),
    (PATTERN_ARCH, "arch", "彩虹拱门"),
    (PATTERN_PYRAMID, "pyramid", "▲ 金字塔"),
    (PATTERN_SPIRAL, "spiral", "螺旋阵"),
    (PATTERN_WAVE, "wave", "波浪阵"),
    (PATTERN_TEXT, "text", "Aa 摆字"),
)
PATTERN_LABELS = {pid: label for pid, _, label in PATTERNS}
PATTERN_KEYS = {key: pid for pid, key, _ in PATTERNS}

SIZES = (
    (0, "compact", "紧凑"),
    (1, "normal", "适中"),
    (2, "full", "铺满"),
)
SIZE_LABELS = {sid: label for sid, _, label in SIZES}

MAX_TEMPLATE_POINTS = 512
TARGET_TEMPLATE_POINTS = 320
MAX_TEXT_LENGTH = 12


# Minimalist single-stroke vector glyphs in a [0..4] x [0..6] cell (y=0 bottom, y=6 top).
_VECTOR_GLYPHS: dict[str, list[list[tuple[float, float]]]] = {
    "A": [[(0, 0), (2, 6), (4, 0)], [(0.8, 2.2), (3.2, 2.2)]],
    "B": [[(0, 0), (0, 6), (2.8, 6), (3.8, 5.2), (3.8, 4.0), (2.8, 3.1), (0, 3.1)],
          [(2.8, 3.1), (4, 2.2), (4, 0.9), (2.8, 0), (0, 0)]],
    "C": [[(4, 5.1), (3.0, 6), (1.2, 6), (0, 4.8), (0, 1.2), (1.2, 0), (3.0, 0), (4, 0.9)]],
    "D": [[(0, 0), (0, 6), (2.4, 6), (3.8, 4.6), (3.8, 1.4), (2.4, 0), (0, 0)]],
    "E": [[(3.8, 6), (0, 6), (0, 0), (3.8, 0)], [(0, 3.1), (3.0, 3.1)]],
    "F": [[(3.8, 6), (0, 6), (0, 0)], [(0, 3.2), (3.0, 3.2)]],
    "G": [[(4, 5.1), (2.9, 6), (1.2, 6), (0, 4.8), (0, 1.2), (1.2, 0), (3.1, 0), (4, 1.0), (4, 2.8), (2.2, 2.8)]],
    "H": [[(0, 6), (0, 0)], [(4, 6), (4, 0)], [(0, 3), (4, 3)]],
    "I": [[(0.6, 6), (3.4, 6)], [(2, 6), (2, 0)], [(0.6, 0), (3.4, 0)]],
    "J": [[(1.0, 6), (3.8, 6)], [(3.0, 6), (3.0, 1.4), (2.0, 0), (0.8, 0), (0, 1.1)]],
    "K": [[(0, 6), (0, 0)], [(3.8, 6), (0, 2.8), (4, 0)]],
    "L": [[(0, 6), (0, 0), (3.8, 0)]],
    "M": [[(0, 0), (0, 6), (2, 2.4), (4, 6), (4, 0)]],
    "N": [[(0, 0), (0, 6), (4, 0), (4, 6)]],
    "O": [[(2, 6), (3.4, 5.4), (4, 3.8), (4, 2.2), (3.4, 0.6), (2, 0),
           (0.6, 0.6), (0, 2.2), (0, 3.8), (0.6, 5.4), (2, 6)]],
    "P": [[(0, 0), (0, 6), (2.8, 6), (4, 5.0), (4, 3.8), (2.8, 2.9), (0, 2.9)]],
    "Q": [[(2, 6), (3.4, 5.4), (4, 3.8), (4, 2.2), (3.4, 0.6), (2, 0),
           (0.6, 0.6), (0, 2.2), (0, 3.8), (0.6, 5.4), (2, 6)],
          [(2.4, 1.8), (4.2, -0.2)]],
    "R": [[(0, 0), (0, 6), (2.8, 6), (4, 5.0), (4, 3.9), (2.8, 3.0), (0, 3.0)],
          [(2.2, 3.0), (4, 0)]],
    "S": [[(3.9, 5.1), (2.9, 6), (1.1, 6), (0.1, 5.1), (0.1, 4.1), (1.1, 3.3),
           (2.9, 2.8), (3.9, 1.9), (3.9, 0.9), (2.9, 0), (1.1, 0), (0.1, 0.9)]],
    "T": [[(0, 6), (4, 6)], [(2, 6), (2, 0)]],
    "U": [[(0, 6), (0, 1.4), (1.1, 0), (2.9, 0), (4, 1.4), (4, 6)]],
    "V": [[(0, 6), (2, 0), (4, 6)]],
    "W": [[(0, 6), (0.9, 0), (2, 3.4), (3.1, 0), (4, 6)]],
    "X": [[(0, 6), (4, 0)], [(4, 6), (0, 0)]],
    "Y": [[(0, 6), (2, 3.0), (4, 6)], [(2, 3.0), (2, 0)]],
    "Z": [[(0, 6), (4, 6), (0, 0), (4, 0)]],
    "0": [[(2, 6), (3.4, 5.3), (4, 3.8), (4, 2.2), (3.4, 0.7), (2, 0),
           (0.6, 0.7), (0, 2.2), (0, 3.8), (0.6, 5.3), (2, 6)],
          [(0.9, 1.3), (3.1, 4.7)]],
    "1": [[(0.9, 4.8), (2.2, 6), (2.2, 0)], [(0.8, 0), (3.6, 0)]],
    "2": [[(0.2, 4.8), (1.1, 6), (2.9, 6), (3.9, 5.0), (3.9, 3.8), (0, 0), (4, 0)]],
    "3": [[(0.2, 5.1), (1.2, 6), (2.9, 6), (3.9, 5.0), (3.9, 4.0), (2.8, 3.1), (1.4, 3.1)],
          [(2.8, 3.1), (4, 2.1), (4, 1.0), (2.9, 0), (1.1, 0), (0.1, 0.9)]],
    "4": [[(3.1, 0), (3.1, 6), (0, 2.1), (4, 2.1)]],
    "5": [[(3.8, 6), (0.3, 6), (0.1, 3.3), (2.7, 3.5), (3.9, 2.5), (3.9, 1.0),
           (2.8, 0), (1.1, 0), (0.1, 0.9)]],
    "6": [[(3.6, 5.3), (2.6, 6), (1.2, 6), (0.1, 4.6), (0, 1.5), (1.0, 0), (2.8, 0),
           (3.9, 1.1), (3.9, 2.4), (2.8, 3.4), (1.1, 3.4), (0, 2.4)]],
    "7": [[(0, 6), (4, 6), (1.4, 0)]],
    "8": [[(2, 3.1), (0.8, 3.7), (0.2, 4.6), (0.8, 5.6), (2, 6), (3.2, 5.6), (3.8, 4.6), (3.2, 3.7), (2, 3.1)],
          [(2, 3.1), (0.7, 2.4), (0, 1.4), (0.8, 0.3), (2, 0), (3.2, 0.3), (4, 1.4), (3.3, 2.4), (2, 3.1)]],
    "9": [[(0.4, 0.7), (1.4, 0), (2.8, 0), (3.9, 1.4), (4, 4.5), (3.0, 6), (1.2, 6),
           (0.1, 4.9), (0.1, 3.6), (1.2, 2.6), (2.9, 2.6), (4, 3.6)]],
    "!": [[(1.2, 6), (1.2, 1.8)], [(1.2, 0.4), (1.2, 0.0)]],
    "?": [[(0.3, 4.8), (1.1, 6), (2.8, 6), (3.8, 5.0), (3.8, 3.9), (2.0, 2.8), (2.0, 1.8)],
          [(2.0, 0.4), (2.0, 0.0)]],
    "+": [[(0.2, 3), (3.8, 3)], [(2, 4.8), (2, 1.2)]],
    "-": [[(0.4, 3), (3.6, 3)]],
    "_": [[(0, 0), (4, 0)]],
    "=": [[(0.3, 3.9), (3.7, 3.9)], [(0.3, 2.1), (3.7, 2.1)]],
    ".": [[(0.8, 0.5), (0.8, 0.0)]],
    ":": [[(0.8, 4.2), (0.8, 3.8)], [(0.8, 1.2), (0.8, 0.8)]],
    "/": [[(0.4, 0), (3.6, 6)]],
    "<": [[(3.6, 5.4), (0.4, 3.0), (3.6, 0.6)]],
    ">": [[(0.4, 5.4), (3.6, 3.0), (0.4, 0.6)]],
    "(": [[(2.4, 6), (1.0, 4.4), (0.7, 3.0), (1.0, 1.6), (2.4, 0)]],
    ")": [[(0.6, 6), (2.0, 4.4), (2.3, 3.0), (2.0, 1.6), (0.6, 0)]],
    "~": [[(0, 3.0), (1.0, 4.1), (2.0, 3.0), (3.0, 1.9), (4.0, 3.0)]],
    "♥": [[(2.5, 4.4), (3.4, 5.8), (4.6, 5.6), (5.0, 4.2), (4.2, 2.4), (2.5, 0.0),
           (0.8, 2.4), (0.0, 4.2), (0.4, 5.6), (1.6, 5.8), (2.5, 4.4)]],
    "❤": [[(2.5, 4.4), (3.4, 5.8), (4.6, 5.6), (5.0, 4.2), (4.2, 2.4), (2.5, 0.0),
           (0.8, 2.4), (0.0, 4.2), (0.4, 5.6), (1.6, 5.8), (2.5, 4.4)]],
    "★": [[(2.5, 6.0), (3.2, 3.9), (5.2, 3.9), (3.6, 2.5), (4.2, 0.2),
           (2.5, 1.6), (0.8, 0.2), (1.4, 2.5), (-0.2, 3.9), (1.8, 3.9), (2.5, 6.0)]],
    "☆": [[(2.5, 6.0), (3.2, 3.9), (5.2, 3.9), (3.6, 2.5), (4.2, 0.2),
           (2.5, 1.6), (0.8, 0.2), (1.4, 2.5), (-0.2, 3.9), (1.8, 3.9), (2.5, 6.0)]],
}


def _polyline_length(pts: list[tuple[float, float]]) -> float:
    return sum(math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
               for i in range(len(pts) - 1))


def _sample_polyline(pts: list[tuple[float, float]], count: int) -> list[tuple[float, float]]:
    if count <= 0 or not pts:
        return []
    if len(pts) == 1 or count == 1:
        return [pts[len(pts) // 2]]
    cum = [0.0]
    for i in range(len(pts) - 1):
        cum.append(cum[-1] + math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]))
    total = cum[-1]
    if total <= 1e-6:
        return [pts[0]] * count
    out = []
    seg = 0
    for i in range(count):
        target = total * i / (count - 1)
        while seg + 1 < len(pts) - 1 and cum[seg + 1] < target:
            seg += 1
        seg_len = cum[seg + 1] - cum[seg]
        frac = (target - cum[seg]) / seg_len if seg_len > 1e-6 else 0.0
        x = pts[seg][0] + (pts[seg + 1][0] - pts[seg][0]) * frac
        y = pts[seg][1] + (pts[seg + 1][1] - pts[seg][1]) * frac
        out.append((x, y))
    return out


def _strokes_to_template(strokes: list[list[tuple[float, float]]],
                         target_points: int = TARGET_TEMPLATE_POINTS) -> tuple[list[tuple[float, float]], float]:
    valid = [s for s in strokes if s]
    if not valid:
        raise ValueError("无法识别该文字的轮廓，请换个文字试试")
    xs = [p[0] for s in valid for p in s]
    ys = [p[1] for s in valid for p in s]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    span_x = max_x - min_x
    span_y = max_y - min_y
    aspect = max(span_x, 1e-3) / max(span_y, 1e-3)
    norm_strokes = [
        [((x - min_x) / span_x if span_x > 1e-6 else 0.5,
          (y - min_y) / span_y if span_y > 1e-6 else 0.5)
         for x, y in s]
        for s in valid
    ]
    # Measure lengths in aspect-corrected space so horizontal/vertical strokes get equal density.
    lengths = [
        sum(math.hypot((s[i + 1][0] - s[i][0]) * aspect, s[i + 1][1] - s[i][1])
            for i in range(len(s) - 1))
        for s in norm_strokes
    ]
    # Give short punctuation dots (like ! ? . :) enough weight to stay visible when subsampled.
    weights = [max(length, 0.25) for length in lengths]
    total_weight = sum(weights)
    budget = max(len(norm_strokes), min(MAX_TEMPLATE_POINTS, target_points))
    if total_weight <= 1e-6:
        pts = [s[0] for s in norm_strokes][:budget]
        return pts, aspect

    counts = [max(1, int(round(budget * w / total_weight))) for w in weights]
    while sum(counts) > MAX_TEMPLATE_POINTS:
        idx = max(range(len(counts)), key=counts.__getitem__)
        if counts[idx] <= 1:
            break
        counts[idx] -= 1

    points = []
    for stroke, cnt in zip(norm_strokes, counts):
        points.extend(_sample_polyline(stroke, cnt))
    return points[:MAX_TEMPLATE_POINTS], aspect


def _vector_text_template(cleaned: str) -> tuple[list[tuple[float, float]], float] | None:
    upper = cleaned.upper()
    if not all(ch == " " or ch in _VECTOR_GLYPHS for ch in upper):
        return None
    strokes: list[list[tuple[float, float]]] = []
    cursor_x = 0.0
    gap = 1.6
    space_w = 2.6
    for ch in upper:
        if ch == " ":
            cursor_x += space_w
            continue
        glyph = _VECTOR_GLYPHS[ch]
        gxs = [p[0] for s in glyph for p in s]
        g_min, g_max = min(gxs), max(gxs)
        g_w = max(1.2, g_max - g_min)
        for stroke in glyph:
            strokes.append([(x - g_min + cursor_x, y) for x, y in stroke])
        cursor_x += g_w + gap
    return _strokes_to_template(strokes)


def _thin_bitmap(grid: list[list[int]]) -> list[list[int]]:
    """Zhang-Suen thinning to turn filled font strokes into clean 1px centerlines."""
    h = len(grid)
    w = len(grid[0]) if h else 0
    if h < 3 or w < 3:
        return grid
    img = [row[:] for row in grid]
    for _ in range(24):
        changed = False
        for step in (0, 1):
            to_clear = []
            for r in range(1, h - 1):
                row_u = img[r - 1]
                row_m = img[r]
                row_d = img[r + 1]
                for c in range(1, w - 1):
                    if not row_m[c]:
                        continue
                    p2 = row_u[c]
                    p3 = row_u[c + 1]
                    p4 = row_m[c + 1]
                    p5 = row_d[c + 1]
                    p6 = row_d[c]
                    p7 = row_d[c - 1]
                    p8 = row_m[c - 1]
                    p9 = row_u[c - 1]
                    b = p2 + p3 + p4 + p5 + p6 + p7 + p8 + p9
                    if not 2 <= b <= 6:
                        continue
                    a = ((not p2 and p3) + (not p3 and p4) + (not p4 and p5)
                         + (not p5 and p6) + (not p6 and p7) + (not p7 and p8)
                         + (not p8 and p9) + (not p9 and p2))
                    if a != 1:
                        continue
                    if step == 0:
                        if p2 * p4 * p6 == 0 and p4 * p6 * p8 == 0:
                            to_clear.append((r, c))
                    else:
                        if p2 * p4 * p8 == 0 and p2 * p6 * p8 == 0:
                            to_clear.append((r, c))
            if to_clear:
                changed = True
                for r, c in to_clear:
                    img[r][c] = 0
        if not changed:
            break
    return img


def _trace_skeleton_strokes(grid: list[list[int]]) -> list[list[tuple[float, float]]]:
    """Walk connected pixels into ordered polylines (preferring stroke endpoints)."""
    h = len(grid)
    w = len(grid[0]) if h else 0
    pixels = {(r, c) for r in range(h) for c in range(w) if grid[r][c]}
    if not pixels:
        return []
    neighbors_8 = ((-1, 0), (1, 0), (0, -1), (0, 1),
                   (-1, -1), (-1, 1), (1, -1), (1, 1))

    def degree(pt):
        r, c = pt
        return sum(1 for dr, dc in neighbors_8 if (r + dr, c + dc) in pixels)

    # Order starts left-to-right so characters stay in reading order; endpoints first.
    ordered_starts = sorted(pixels, key=lambda p: (degree(p) != 1, p[1], p[0]))
    visited = set()
    strokes = []
    for start in ordered_starts:
        if start in visited:
            continue
        path = []
        cur = start
        prev_dir = None
        while cur is not None:
            visited.add(cur)
            path.append((float(cur[1]), float(h - 1 - cur[0])))
            r, c = cur
            candidates = []
            for dr, dc in neighbors_8:
                nxt = (r + dr, c + dc)
                if nxt in pixels and nxt not in visited:
                    # Prefer continuing straight along the current stroke direction.
                    align = -(dr * prev_dir[0] + dc * prev_dir[1]) if prev_dir else 0
                    cardinal = 0 if (dr == 0 or dc == 0) else 1
                    candidates.append((align, cardinal, nxt, (dr, dc)))
            if not candidates:
                break
            candidates.sort()
            _, _, cur, prev_dir = candidates[0]
        strokes.append(path)
    # Sort strokes left-to-right by their starting x so uniform sampling spans chars cleanly.
    strokes.sort(key=lambda s: (min(p[0] for p in s), -max(p[1] for p in s)))
    return strokes


def _rasterize_gdi_template(cleaned: str) -> tuple[list[tuple[float, float]], float]:
    if sys.platform != "win32":
        raise ValueError("当前系统不支持非英文字符摆字，请输入字母、数字或 ♥ ★ 符号")
    gdi32 = ctypes.windll.gdi32
    user32 = ctypes.windll.user32

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
            ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
            ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG),
            ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
            ("biClrImportant", wt.DWORD),
        ]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]

    class SIZE(ctypes.Structure):
        _fields_ = [("cx", wt.LONG), ("cy", wt.LONG)]

    gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
    gdi32.CreateCompatibleDC.restype = wt.HDC
    gdi32.CreateFontW.argtypes = [
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD,
        wt.DWORD, wt.LPCWSTR,
    ]
    gdi32.CreateFontW.restype = wt.HFONT
    gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
    gdi32.SelectObject.restype = wt.HGDIOBJ
    gdi32.GetTextExtentPoint32W.argtypes = [wt.HDC, wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(SIZE)]
    gdi32.GetTextExtentPoint32W.restype = wt.BOOL
    gdi32.CreateDIBSection.argtypes = [
        wt.HDC, ctypes.POINTER(BITMAPINFO), wt.UINT,
        ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD,
    ]
    gdi32.CreateDIBSection.restype = wt.HBITMAP
    gdi32.TextOutW.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, wt.LPCWSTR, ctypes.c_int]
    gdi32.TextOutW.restype = wt.BOOL
    gdi32.SetTextColor.argtypes = [wt.HDC, wt.COLORREF]
    gdi32.SetTextColor.restype = wt.COLORREF
    gdi32.SetBkMode.argtypes = [wt.HDC, ctypes.c_int]
    gdi32.SetBkMode.restype = ctypes.c_int
    gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
    gdi32.DeleteObject.restype = wt.BOOL
    gdi32.DeleteDC.argtypes = [wt.HDC]
    gdi32.DeleteDC.restype = wt.BOOL

    font_h = 34 if len(cleaned) <= 2 else 30 if len(cleaned) <= 4 else 26
    hdc = gdi32.CreateCompatibleDC(0)
    if not hdc:
        raise RuntimeError("无法创建文字渲染画布")
    hfont = 0
    old_font = 0
    hbmp = 0
    old_bmp = 0
    try:
        # NONANTIALIASED_QUALITY (3) produces sharp monochrome strokes for thinning.
        hfont = gdi32.CreateFontW(
            -font_h, 0, 0, 0, 500, 0, 0, 0, 1, 0, 0, 3, 0, "Microsoft YaHei UI")
        if not hfont:
            raise RuntimeError("无法创建系统字体")
        old_font = gdi32.SelectObject(hdc, hfont)
        utf16_len = len(cleaned.encode("utf-16-le")) // 2
        sz = SIZE()
        if not gdi32.GetTextExtentPoint32W(hdc, cleaned, utf16_len, ctypes.byref(sz)):
            raise RuntimeError("无法测量文字尺寸")
        pad = 6
        width = max(16, min(1024, int(sz.cx) + pad * 2))
        height = max(16, min(256, int(sz.cy) + pad * 2))

        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height  # top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB
        bits = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(hdc, ctypes.byref(bmi), 0, ctypes.byref(bits), 0, 0)
        if not hbmp or not bits.value:
            raise RuntimeError("无法分配文字位图")
        old_bmp = gdi32.SelectObject(hdc, hbmp)

        buf_size = width * height * 4
        ctypes.memset(bits, 0xFF, buf_size)
        gdi32.SetBkMode(hdc, 1)  # TRANSPARENT
        gdi32.SetTextColor(hdc, 0x00000000)
        gdi32.TextOutW(hdc, pad, pad, cleaned, utf16_len)
        gdi32.GdiFlush()
        raw = ctypes.string_at(bits.value, buf_size)
    finally:
        if old_bmp:
            gdi32.SelectObject(hdc, old_bmp)
        if old_font:
            gdi32.SelectObject(hdc, old_font)
        if hbmp:
            gdi32.DeleteObject(hbmp)
        if hfont:
            gdi32.DeleteObject(hfont)
        gdi32.DeleteDC(hdc)

    rows = []
    min_r, max_r, min_c, max_c = height, -1, width, -1
    for r in range(height):
        row = [0] * width
        base = r * width * 4
        for c in range(width):
            # BGRA pixel: ink drawn in black has B/G/R near 0.
            if raw[base + c * 4] < 128:
                row[c] = 1
                if r < min_r:
                    min_r = r
                if r > max_r:
                    max_r = r
                if c < min_c:
                    min_c = c
                if c > max_c:
                    max_c = c
        rows.append(row)
    if max_r < min_r or max_c < min_c:
        raise ValueError("该文字未渲染出可见笔画，请换个文字试试")

    cropped = [[0] * (max_c - min_c + 3)]
    for r in range(min_r, max_r + 1):
        cropped.append([0] + rows[r][min_c:max_c + 1] + [0])
    cropped.append([0] * (max_c - min_c + 3))

    thinned = _thin_bitmap(cropped)
    ink_count = sum(sum(r) for r in thinned)
    grid = thinned if ink_count >= 4 else cropped
    strokes = _trace_skeleton_strokes(grid)
    return _strokes_to_template(strokes)


def text_to_template(text: str) -> tuple[list[tuple[float, float]], float]:
    """Convert short text (ASCII or Unicode/CJK) into normalized (x, y) template points."""
    cleaned = " ".join((text or "").strip().split())
    if not cleaned:
        raise ValueError("请输入要摆出的文字（例如 CAT、666、猫）")
    if len(cleaned) > MAX_TEXT_LENGTH:
        raise ValueError(f"摆字最多支持 {MAX_TEXT_LENGTH} 个字符")
    vector = _vector_text_template(cleaned)
    if vector is not None:
        return vector
    return _rasterize_gdi_template(cleaned)


class ManagedArrange(ManagedMatchmaking):
    """Bridge for BongoArrange.dll (BongoHelper.CatArrangerV1)."""

    ASSEMBLY = "BongoArrange"
    NAMESPACE = "BongoHelper"
    CLASS = "CatArrangerV1"
    FIELDS = (
        "Instance", "State", "Serial", "Pattern", "Size", "IncludeMainCat",
        "AutoReflow", "ActiveLayout", "TemplateCount", "TemplateAspect",
        "ArrangedCount", "HiddenCount", "CanUndo", "AppliedPattern",
        "ReflowCount", "TemplateXY", "Message",
    )
    STATIC_FIELDS = frozenset(("Instance", "TemplateXY", "Message"))
    METHODS = ("Run", "Undo", "SyncAuto")

    def request(self, *, pattern: int = PATTERN_HEART, size: int = 1,
                include_main: bool = False, auto_reflow: bool = True,
                template: tuple[list[tuple[float, float]], float] | None = None,
                action: str = "Run"):
        if action not in self.METHODS:
            raise ValueError("invalid arrange action")
        self.load()
        instance = self.instance()
        if not instance:
            raise RuntimeError("猫猫排布模块实例不可用")
        if action == "Run":
            if pattern not in PATTERN_LABELS:
                raise ValueError("无效的阵型编号")
            if size not in SIZE_LABELS:
                raise ValueError("无效的阵型规模")
            if pattern == PATTERN_TEXT:
                if not template or not template[0]:
                    raise ValueError("请先输入要摆出的文字")
                points, aspect = template
                if len(points) > MAX_TEMPLATE_POINTS:
                    points = points[:MAX_TEMPLATE_POINTS]
                array = self.proc.read_u64(self._static_slot("TemplateXY"))
                if not array or self.proc.read_u64(array + 0x18) < len(points) * 2:
                    raise RuntimeError("摆字缓冲区不可用")
                payload = bytearray()
                for x, y in points:
                    payload.extend(struct.pack("<2f", float(x), float(y)))
                self.proc.write(array + 0x20, bytes(payload))
                self.proc.write(instance + self.handles["TemplateCount"]["offset"],
                                struct.pack("<i", len(points)))
                self.proc.write(instance + self.handles["TemplateAspect"]["offset"],
                                struct.pack("<f", float(aspect)))
            self.proc.write(instance + self.handles["Pattern"]["offset"],
                            struct.pack("<i", pattern))
            self.proc.write(instance + self.handles["Size"]["offset"],
                            struct.pack("<i", size))
            self.proc.write(instance + self.handles["IncludeMainCat"]["offset"],
                            struct.pack("<i", int(bool(include_main))))
            self.proc.write(instance + self.handles["AutoReflow"]["offset"],
                            struct.pack("<i", int(bool(auto_reflow))))
        elif action == "SyncAuto":
            self.proc.write(instance + self.handles["AutoReflow"]["offset"],
                            struct.pack("<i", int(bool(auto_reflow))))
        return self.handles[action]["member"], instance

    def set_auto_reflow(self, enabled: bool) -> bool:
        """Directly toggle the pinned AutoReflow flag without needing a main-thread call."""
        if self.handles is None:
            return False
        instance = self.instance()
        if not instance:
            return False
        self.proc.write(instance + self.handles["AutoReflow"]["offset"],
                        struct.pack("<i", int(bool(enabled))))
        return True

    def snapshot(self) -> dict:
        self.load()
        instance = self.instance()
        if not instance:
            raise RuntimeError("猫猫排布模块实例不可用")

        def integer(name):
            return struct.unpack("<i", self.proc.read(
                instance + self.handles[name]["offset"], 4))[0]

        def text(name):
            slot = self._static_slot(name)
            pointer = self.proc.read_u64(slot)
            if not pointer:
                return ""
            size = struct.unpack("<i", self.proc.read(pointer + 16, 4))[0]
            if not 0 <= size <= 4096:
                raise RuntimeError("排布模块返回的文字长度无效")
            return self.proc.read(pointer + 20, size * 2).decode("utf-16-le", "replace")

        serial = integer("Serial")
        state = integer("State")
        result = {
            "state": state,
            "serial": serial,
            "pattern": integer("Pattern"),
            "size": integer("Size"),
            "include_main": bool(integer("IncludeMainCat")),
            "auto_reflow": bool(integer("AutoReflow")),
            "active_layout": bool(integer("ActiveLayout")),
            "arranged": integer("ArrangedCount"),
            "hidden": integer("HiddenCount"),
            "can_undo": bool(integer("CanUndo")),
            "applied_pattern": integer("AppliedPattern"),
            "reflow_count": integer("ReflowCount"),
            "message": text("Message"),
            "receiver": instance,
        }
        if (state not in range(5) or integer("Serial") != serial
                or integer("State") != state or self.instance() != instance):
            raise OSError("排布状态正在更新，稍后重新读取")
        return result
