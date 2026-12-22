using System;
using System.Collections;
using System.Collections.Generic;
using System.Reflection;
using System.Runtime.InteropServices;
using BongoCat;
using BongoCat.Multiplayer;
using BongoCat.Multiplayer.Spawning;
using Heathen.SteamworksIntegration;
using UnityEngine;

[assembly: System.Runtime.CompilerServices.RuntimeCompatibility]

namespace BongoHelper
{
    public struct ArrangeBounds
    {
        public float XMin;
        public float XMax;
        public float YMin;
        public float YMax;
        public float ScaleFactor;
        public float CatWidth;
        public float Inset;
    }

    public struct ArrangePlacement
    {
        public float X;
        public float Y;
        public int RotationState;
        // -1 = keep current flip, 0 = face right (false), 1 = face left (true)
        public int FlipMode;
    }

    public static class ArrangeLayout
    {
        public const int PatternHeart = 0;
        public const int PatternCatFace = 1;
        public const int PatternStar = 2;
        public const int PatternRing = 3;
        public const int PatternArch = 4;
        public const int PatternPyramid = 5;
        public const int PatternSpiral = 6;
        public const int PatternWave = 7;
        public const int PatternText = 8;
        public const int MaxPattern = PatternText;

        public const int SizeCompact = 0;
        public const int SizeNormal = 1;
        public const int SizeFull = 2;

        public const int MaxTemplatePoints = 512;
        private const double Pi = 3.14159265358979323846;

        public static void QuarterTurn(float x, float y, int rotationState, out float outX, out float outY)
        {
            int rot = ((rotationState % 4) + 4) % 4;
            switch (rot)
            {
                case 1:
                    outX = -y;
                    outY = x;
                    return;
                case 2:
                    outX = -x;
                    outY = -y;
                    return;
                case 3:
                    outX = y;
                    outY = -x;
                    return;
                default:
                    outX = x;
                    outY = y;
                    return;
            }
        }

        public static void ClampOnScreen(ArrangeBounds bounds, float x, float y, int rotationState,
            out float outX, out float outY)
        {
            float scale = bounds.ScaleFactor > 0.01f ? bounds.ScaleFactor : 1f;
            float upX, upY, rightX, rightY;
            QuarterTurn(0f, 75f * scale, rotationState, out upX, out upY);
            QuarterTurn(50f * scale, 0f, rotationState, out rightX, out rightY);

            float minX = bounds.XMin - Math.Min(0f, upX) + Math.Abs(rightX);
            float maxX = bounds.XMax - Math.Max(0f, upX) - Math.Abs(rightX);
            float minY = bounds.YMin - Math.Min(0f, upY) + Math.Abs(rightY);
            float maxY = bounds.YMax - Math.Max(0f, upY) - Math.Abs(rightY);

            outX = ClampSafe(x, minX, maxX);
            outY = ClampSafe(y, minY, maxY);
        }

        private static float ClampSafe(float value, float min, float max)
        {
            if (min > max)
                return (min + max) * 0.5f;
            if (value < min)
                return min;
            if (value > max)
                return max;
            return value;
        }

        public static float SizeScale(int size)
        {
            if (size == SizeCompact)
                return 0.64f;
            if (size == SizeFull)
                return 0.96f;
            return 0.82f;
        }

        public static bool UsesMainCenter(int pattern)
        {
            return pattern == PatternHeart
                || pattern == PatternCatFace
                || pattern == PatternStar
                || pattern == PatternRing
                || pattern == PatternArch
                || pattern == PatternSpiral;
        }

        public static void GetSafeCanvas(ArrangeBounds bounds,
            out float xMin, out float xMax, out float yMin, out float yMax,
            out float cx, out float cy, out float w, out float h)
        {
            float scale = bounds.ScaleFactor > 0.01f ? bounds.ScaleFactor : 1f;
            float padX = 60f * scale;
            float padTop = 85f * scale;
            xMin = bounds.XMin + padX;
            xMax = bounds.XMax - padX;
            if (xMin > xMax)
            {
                float midX = (bounds.XMin + bounds.XMax) * 0.5f;
                xMin = xMax = midX;
            }
            yMin = bounds.YMin;
            yMax = bounds.YMax - padTop;
            if (yMin > yMax)
            {
                float midY = (bounds.YMin + bounds.YMax) * 0.5f;
                yMin = yMax = midY;
            }
            w = Math.Max(0f, xMax - xMin);
            h = Math.Max(0f, yMax - yMin);
            cx = (xMin + xMax) * 0.5f;
            cy = (yMin + yMax) * 0.5f;
        }

        public static ArrangePlacement ComputeMainVipPlacement(int pattern, int size, ArrangeBounds bounds)
        {
            float xMin, xMax, yMin, yMax, cx, cy, w, h;
            GetSafeCanvas(bounds, out xMin, out xMax, out yMin, out yMax, out cx, out cy, out w, out h);
            float scale = SizeScale(size);
            float r = Math.Min(w, h) * 0.5f * scale;
            float tx = cx;
            float ty = cy;
            if (pattern == PatternHeart)
                ty = cy - 0.08f * r;
            else if (pattern == PatternCatFace)
                ty = cy - 0.06f * r;
            else if (pattern == PatternArch)
                ty = yMin;
            float ox, oy;
            ClampOnScreen(bounds, tx, ty, 0, out ox, out oy);
            return new ArrangePlacement { X = ox, Y = oy, RotationState = 0, FlipMode = 0 };
        }

        public static ArrangePlacement[] ComputeSlots(
            int pattern, int size, ArrangeBounds bounds, int count,
            bool hasMainCenter, float[] templateXY, int templateCount, float templateAspect)
        {
            if (count <= 0)
                return new ArrangePlacement[0];
            switch (pattern)
            {
                case PatternHeart:
                    return ComputeHeart(bounds, size, count);
                case PatternCatFace:
                    return ComputeCatFace(bounds, size, count);
                case PatternStar:
                    return ComputeStar(bounds, size, count);
                case PatternRing:
                    return ComputeRing(bounds, size, count);
                case PatternArch:
                    return ComputeArch(bounds, size, count);
                case PatternPyramid:
                    return ComputePyramid(bounds, size, count, hasMainCenter);
                case PatternSpiral:
                    return ComputeSpiral(bounds, size, count, hasMainCenter);
                case PatternWave:
                    return ComputeWave(bounds, size, count);
                case PatternText:
                    return ComputeText(bounds, size, count, templateXY, templateCount, templateAspect);
                default:
                    throw new ArgumentOutOfRangeException("pattern", "Unknown arrange pattern.");
            }
        }

        private static ArrangePlacement[] ResamplePolyline(
            float[] xs, float[] ys, int polyCount, bool closed, int count,
            ArrangeBounds bounds, float faceCenterX, bool faceInward)
        {
            ArrangePlacement[] result = new ArrangePlacement[count];
            if (polyCount <= 0)
            {
                float fx, fy;
                ClampOnScreen(bounds, faceCenterX, (bounds.YMin + bounds.YMax) * 0.5f, 0, out fx, out fy);
                for (int i = 0; i < count; ++i)
                    result[i] = new ArrangePlacement { X = fx, Y = fy, RotationState = 0, FlipMode = 0 };
                return result;
            }
            if (polyCount == 1)
            {
                float sx, sy;
                ClampOnScreen(bounds, xs[0], ys[0], 0, out sx, out sy);
                int flip = faceInward ? (sx > faceCenterX + 2f ? 1 : 0) : 0;
                for (int i = 0; i < count; ++i)
                    result[i] = new ArrangePlacement { X = sx, Y = sy, RotationState = 0, FlipMode = flip };
                return result;
            }

            int segCount = closed ? polyCount : polyCount - 1;
            float[] cum = new float[segCount + 1];
            cum[0] = 0f;
            for (int i = 0; i < segCount; ++i)
            {
                int next = (i + 1) % polyCount;
                float dx = xs[next] - xs[i];
                float dy = ys[next] - ys[i];
                cum[i + 1] = cum[i] + (float)Math.Sqrt(dx * dx + dy * dy);
            }
            float total = cum[segCount];
            int seg = 0;
            for (int i = 0; i < count; ++i)
            {
                float target;
                if (total <= 0.0001f)
                    target = 0f;
                else if (closed)
                    target = total * i / count;
                else if (count == 1)
                    target = total * 0.5f;
                else
                    target = total * i / (count - 1);

                while (seg + 1 < segCount && cum[seg + 1] < target)
                    ++seg;
                float segLen = cum[seg + 1] - cum[seg];
                float frac = segLen > 0.0001f ? (target - cum[seg]) / segLen : 0f;
                int a = seg % polyCount;
                int b = (seg + 1) % polyCount;
                float px = xs[a] + (xs[b] - xs[a]) * frac;
                float py = ys[a] + (ys[b] - ys[a]) * frac;
                float cx, cy;
                ClampOnScreen(bounds, px, py, 0, out cx, out cy);
                int flip = faceInward ? (cx > faceCenterX + 2f ? 1 : 0) : 0;
                result[i] = new ArrangePlacement { X = cx, Y = cy, RotationState = 0, FlipMode = flip };
            }
            return result;
        }

        private static ArrangePlacement[] ComputeHeart(ArrangeBounds bounds, int size, int count)
        {
            float xMin, xMax, yMin, yMax, cx, cy, w, h;
            GetSafeCanvas(bounds, out xMin, out xMax, out yMin, out yMax, out cx, out cy, out w, out h);
            float scale = SizeScale(size);
            // Raw heart spans x in [-16, 16] (width 32), y in [-17, 12] (height 29, mid -2.5).
            float unit = Math.Min(w / 32f, h / 29f) * scale;
            const int samples = 360;
            float[] xs = new float[samples];
            float[] ys = new float[samples];
            for (int i = 0; i < samples; ++i)
            {
                double t = (2.0 * Pi * i) / samples;
                double s = Math.Sin(t);
                double hx = 16.0 * s * s * s;
                double hy = 13.0 * Math.Cos(t) - 5.0 * Math.Cos(2.0 * t)
                    - 2.0 * Math.Cos(3.0 * t) - Math.Cos(4.0 * t) + 2.5;
                xs[i] = cx + (float)hx * unit;
                ys[i] = cy + (float)hy * unit;
            }
            return ResamplePolyline(xs, ys, samples, true, count, bounds, cx, true);
        }

        private static ArrangePlacement[] ComputeCatFace(ArrangeBounds bounds, int size, int count)
        {
            float xMin, xMax, yMin, yMax, cx, cy, w, h;
            GetSafeCanvas(bounds, out xMin, out xMax, out yMin, out yMax, out cx, out cy, out w, out h);
            float scale = SizeScale(size);
            // Silhouette spans x in [-0.96, 0.96] (1.92), y in [-0.80, 0.98] (1.78, mid +0.09).
            float unit = Math.Min(w / 1.92f, h / 1.78f) * scale;
            List<float> xs = new List<float>(320);
            List<float> ys = new List<float>(320);

            // Start at top-center forehead (90 deg) and go clockwise for exact symmetry.
            // 1) Forehead right half: 90 deg -> 69 deg on cheek ellipse (0.96 cos t, -0.08 + 0.72 sin t)
            AppendEllipseArc(xs, ys, 90.0, 69.0, 20, 0.96, 0.72, -0.08);
            // 2) Right ear: inner base -> ear tip (+0.70, +0.98) -> outer base (36 deg on ellipse)
            double rOutX = 0.96 * Math.Cos(36.0 * Pi / 180.0);
            double rOutY = -0.08 + 0.72 * Math.Sin(36.0 * Pi / 180.0);
            AppendLine(xs, ys, xs[xs.Count - 1], ys[ys.Count - 1], 0.70, 0.98, 24);
            AppendLine(xs, ys, 0.70, 0.98, rOutX, rOutY, 24);
            // 3) Right cheek -> chin -> left cheek: 36 deg clockwise down to -216 deg (144 deg)
            AppendEllipseArc(xs, ys, 36.0, -216.0, 160, 0.96, 0.72, -0.08);
            // 4) Left ear: outer base -> ear tip (-0.70, +0.98) -> inner base (111 deg on ellipse)
            double lInX = 0.96 * Math.Cos(111.0 * Pi / 180.0);
            double lInY = -0.08 + 0.72 * Math.Sin(111.0 * Pi / 180.0);
            AppendLine(xs, ys, xs[xs.Count - 1], ys[ys.Count - 1], -0.70, 0.98, 24);
            AppendLine(xs, ys, -0.70, 0.98, lInX, lInY, 24);
            // 5) Forehead left half: 111 deg -> 90 deg (skip final duplicate of start point)
            AppendEllipseArc(xs, ys, 111.0, 90.0, 20, 0.96, 0.72, -0.08);
            if (xs.Count > 1)
            {
                xs.RemoveAt(xs.Count - 1);
                ys.RemoveAt(ys.Count - 1);
            }

            float[] px = new float[xs.Count];
            float[] py = new float[ys.Count];
            for (int i = 0; i < xs.Count; ++i)
            {
                px[i] = cx + xs[i] * unit;
                py[i] = cy + (ys[i] - 0.09f) * unit;
            }
            return ResamplePolyline(px, py, px.Length, true, count, bounds, cx, true);
        }

        private static void AppendEllipseArc(List<float> xs, List<float> ys,
            double startDeg, double endDeg, int steps, double rx, double ry, double yOff)
        {
            int startIdx = xs.Count > 0 ? 1 : 0;
            for (int i = startIdx; i <= steps; ++i)
            {
                double deg = startDeg + (endDeg - startDeg) * i / steps;
                double rad = deg * Pi / 180.0;
                xs.Add((float)(rx * Math.Cos(rad)));
                ys.Add((float)(yOff + ry * Math.Sin(rad)));
            }
        }

        private static void AppendLine(List<float> xs, List<float> ys,
            double x0, double y0, double x1, double y1, int steps)
        {
            for (int i = 1; i <= steps; ++i)
            {
                double t = (double)i / steps;
                xs.Add((float)(x0 + (x1 - x0) * t));
                ys.Add((float)(y0 + (y1 - y0) * t));
            }
        }

        private static ArrangePlacement[] ComputeStar(ArrangeBounds bounds, int size, int count)
        {
            float xMin, xMax, yMin, yMax, cx, cy, w, h;
            GetSafeCanvas(bounds, out xMin, out xMax, out yMin, out yMax, out cx, out cy, out w, out h);
            float scale = SizeScale(size);
            float outerR = Math.Min(w, h) * 0.5f * scale;
            float innerR = outerR * 0.42f;
            float[] xs = new float[10];
            float[] ys = new float[10];
            for (int i = 0; i < 10; ++i)
            {
                double angle = Pi * 0.5 - i * (Pi / 5.0);
                float r = (i % 2 == 0) ? outerR : innerR;
                xs[i] = cx + r * (float)Math.Cos(angle);
                ys[i] = cy + r * (float)Math.Sin(angle);
            }
            return ResamplePolyline(xs, ys, 10, true, count, bounds, cx, true);
        }

        private static ArrangePlacement[] ComputeRing(ArrangeBounds bounds, int size, int count)
        {
            float xMin, xMax, yMin, yMax, cx, cy, w, h;
            GetSafeCanvas(bounds, out xMin, out xMax, out yMin, out yMax, out cx, out cy, out w, out h);
            float scale = SizeScale(size);
            float outerR = Math.Min(w, h) * 0.5f * scale;
            float catW = bounds.CatWidth > 1f ? bounds.CatWidth : 100f;

            // Split into 2 concentric rings automatically if a single ring gets crowded.
            double circumference = 2.0 * Pi * outerR;
            bool dualRing = count >= 24 && outerR > catW * 1.4f && (circumference / count) < catW * 0.58f;
            ArrangePlacement[] result = new ArrangePlacement[count];
            if (!dualRing)
            {
                FillCircle(result, 0, count, cx, cy, outerR, bounds);
                return result;
            }
            float innerR = outerR * 0.62f;
            int innerCount = Math.Max(6, (int)Math.Round(count * (innerR / (outerR + innerR))));
            int outerCount = count - innerCount;
            FillCircle(result, 0, outerCount, cx, cy, outerR, bounds);
            FillCircle(result, outerCount, innerCount, cx, cy, innerR, bounds);
            return result;
        }

        private static void FillCircle(ArrangePlacement[] target, int offset, int count,
            float cx, float cy, float radius, ArrangeBounds bounds)
        {
            for (int i = 0; i < count; ++i)
            {
                double angle = Pi * 0.5 - (2.0 * Pi * i) / count;
                float px = cx + radius * (float)Math.Cos(angle);
                float py = cy + radius * (float)Math.Sin(angle);
                float ox, oy;
                ClampOnScreen(bounds, px, py, 0, out ox, out oy);
                int flip = ox > cx + 2f ? 1 : 0;
                target[offset + i] = new ArrangePlacement { X = ox, Y = oy, RotationState = 0, FlipMode = flip };
            }
        }

        private static ArrangePlacement[] ComputeArch(ArrangeBounds bounds, int size, int count)
        {
            float xMin, xMax, yMin, yMax, cx, cy, w, h;
            GetSafeCanvas(bounds, out xMin, out xMax, out yMin, out yMax, out cx, out cy, out w, out h);
            float scale = SizeScale(size);
            float rx = w * 0.5f * scale;
            float ry = h * scale;
            const int samples = 240;
            float[] xs = new float[samples + 1];
            float[] ys = new float[samples + 1];
            for (int i = 0; i <= samples; ++i)
            {
                double angle = Pi * (1.0 - (double)i / samples);
                xs[i] = cx + rx * (float)Math.Cos(angle);
                ys[i] = yMin + ry * (float)Math.Sin(angle);
            }
            return ResamplePolyline(xs, ys, samples + 1, false, count, bounds, cx, true);
        }

        private static ArrangePlacement[] ComputePyramid(ArrangeBounds bounds, int size, int count, bool reserveApex)
        {
            float xMin, xMax, yMin, yMax, cx, cy, w, h;
            GetSafeCanvas(bounds, out xMin, out xMax, out yMin, out yMax, out cx, out cy, out w, out h);
            float catW = bounds.CatWidth > 1f ? bounds.CatWidth : 100f;
            float spacingMult = size == SizeCompact ? 0.85f : (size == SizeFull ? 1.35f : 1.08f);
            float prefX = catW * spacingMult;
            float prefY = catW * (size == SizeCompact ? 0.72f : (size == SizeFull ? 1.05f : 0.86f));

            List<int> rowCounts = new List<int>();
            int baseCount = 1;
            if (reserveApex && count > 1)
            {
                int lower = count - 1;
                if (lower == 1)
                {
                    rowCounts.Add(1);
                }
                else
                {
                    baseCount = 2;
                    while (baseCount * (baseCount + 1) / 2 - 1 < lower)
                        ++baseCount;
                    int remaining = lower;
                    int widthNow = baseCount;
                    while (remaining > 0)
                    {
                        int take = Math.Min(remaining, Math.Max(2, widthNow));
                        if (remaining - take == 1 && take > 2)
                            --take;
                        rowCounts.Add(take);
                        remaining -= take;
                        if (widthNow > 2)
                            --widthNow;
                    }
                }
                rowCounts.Add(1);
            }
            else
            {
                while (baseCount * (baseCount + 1) / 2 < count)
                    ++baseCount;
                int remaining = count;
                int widthNow = baseCount;
                while (remaining > 0)
                {
                    int take = Math.Min(remaining, Math.Max(1, widthNow));
                    rowCounts.Add(take);
                    remaining -= take;
                    --widthNow;
                }
            }

            int rows = rowCounts.Count;
            int maxRow = 1;
            for (int r = 0; r < rows; ++r)
                if (rowCounts[r] > maxRow)
                    maxRow = rowCounts[r];
            float maxSpanW = w * SizeScale(size);
            float maxSpanH = h * SizeScale(size);
            float stepX = maxRow > 1 ? Math.Min(prefX, maxSpanW / (maxRow - 1)) : 0f;
            float stepY = rows > 1 ? Math.Min(prefY, maxSpanH / (rows - 1)) : 0f;

            ArrangePlacement[] result = new ArrangePlacement[count];
            int idx = 0;
            for (int r = 0; r < rows; ++r)
            {
                int rc = rowCounts[r];
                float rowW = rc > 1 ? stepX * (rc - 1) : 0f;
                float startX = cx - rowW * 0.5f;
                float y = yMin + stepY * r;
                for (int c = 0; c < rc; ++c)
                {
                    float ox, oy;
                    ClampOnScreen(bounds, startX + stepX * c, y, 0, out ox, out oy);
                    result[idx++] = new ArrangePlacement { X = ox, Y = oy, RotationState = 0, FlipMode = 0 };
                }
            }
            return result;
        }

        private static ArrangePlacement[] ComputeSpiral(ArrangeBounds bounds, int size, int count, bool hasMainCenter)
        {
            float xMin, xMax, yMin, yMax, cx, cy, w, h;
            GetSafeCanvas(bounds, out xMin, out xMax, out yMin, out yMax, out cx, out cy, out w, out h);
            float scale = SizeScale(size);
            float maxR = Math.Min(w, h) * 0.5f * scale;
            float catW = bounds.CatWidth > 1f ? bounds.CatWidth : 100f;
            float minR = hasMainCenter ? Math.Min(maxR * 0.30f, catW * 1.1f) : maxR * 0.08f;
            if (minR > maxR)
                minR = maxR;
            double turns = 1.25 + Math.Sqrt(count) * 0.35;
            if (turns < 1.5) turns = 1.5;
            if (turns > 4.2) turns = 4.2;

            const int samples = 360;
            float[] xs = new float[samples + 1];
            float[] ys = new float[samples + 1];
            for (int i = 0; i <= samples; ++i)
            {
                double u = (double)i / samples;
                double theta = Pi * 0.5 - u * turns * 2.0 * Pi;
                double r = minR + (maxR - minR) * u;
                xs[i] = cx + (float)(r * Math.Cos(theta));
                ys[i] = cy + (float)(r * Math.Sin(theta));
            }
            return ResamplePolyline(xs, ys, samples + 1, false, count, bounds, cx, false);
        }

        private static ArrangePlacement[] ComputeWave(ArrangeBounds bounds, int size, int count)
        {
            float xMin, xMax, yMin, yMax, cx, cy, w, h;
            GetSafeCanvas(bounds, out xMin, out xMax, out yMin, out yMax, out cx, out cy, out w, out h);
            float scale = SizeScale(size);
            float spanW = w * scale;
            float left = cx - spanW * 0.5f;
            float amp = Math.Min(h * 0.30f * scale, h * 0.38f);
            double cycles = count >= 14 ? 2.0 : 1.5;

            const int samples = 240;
            float[] xs = new float[samples + 1];
            float[] ys = new float[samples + 1];
            for (int i = 0; i <= samples; ++i)
            {
                double u = (double)i / samples;
                xs[i] = left + spanW * (float)u;
                ys[i] = cy + amp * (float)Math.Sin(u * cycles * 2.0 * Pi);
            }
            return ResamplePolyline(xs, ys, samples + 1, false, count, bounds, cx, false);
        }

        private static ArrangePlacement[] ComputeText(
            ArrangeBounds bounds, int size, int count,
            float[] templateXY, int templateCount, float templateAspect)
        {
            if (templateXY == null || templateCount <= 0 || templateXY.Length < templateCount * 2)
                return ComputeWave(bounds, size, count);
            int usable = Math.Min(templateCount, Math.Min(MaxTemplatePoints, templateXY.Length / 2));
            float xMin, xMax, yMin, yMax, cx, cy, w, h;
            GetSafeCanvas(bounds, out xMin, out xMax, out yMin, out yMax, out cx, out cy, out w, out h);
            float scale = SizeScale(size);
            float targetW = Math.Max(1f, w * scale);
            float targetH = Math.Max(1f, h * scale);
            float aspect = templateAspect > 0.05f ? ClampSafe(templateAspect, 0.25f, 10f) : 1f;

            float boxW, boxH;
            if (targetW / targetH > aspect)
            {
                boxH = targetH;
                boxW = boxH * aspect;
            }
            else
            {
                boxW = targetW;
                boxH = boxW / aspect;
            }
            float originX = cx - boxW * 0.5f;
            float originY = cy - boxH * 0.5f;

            ArrangePlacement[] result = new ArrangePlacement[count];
            for (int i = 0; i < count; ++i)
            {
                int idx;
                if (count == 1)
                    idx = usable / 2;
                else if (count <= usable)
                    idx = (int)Math.Floor(((double)i + 0.5) * usable / count);
                else
                    idx = i % usable;
                if (idx < 0) idx = 0;
                if (idx >= usable) idx = usable - 1;

                float nx = ClampSafe(templateXY[idx * 2], 0f, 1f);
                float ny = ClampSafe(templateXY[idx * 2 + 1], 0f, 1f);
                float ox, oy;
                ClampOnScreen(bounds, originX + nx * boxW, originY + ny * boxH, 0, out ox, out oy);
                result[i] = new ArrangePlacement { X = ox, Y = oy, RotationState = 0, FlipMode = 0 };
            }
            return result;
        }
    }

    [StructLayout(LayoutKind.Sequential)]
    public sealed class CatArrangerV1
    {
        public const int Idle = 0, Success = 1, Empty = 2, Blocked = 3, Failed = 4;

        public static CatArrangerV1 Instance;
        private static GCHandle _pin;
        private static GCHandle _templatePin;

        public volatile int State;
        public volatile int Serial;
        public int Pattern;
        public int Size = ArrangeLayout.SizeNormal;
        public int IncludeMainCat;
        public volatile int AutoReflow = 1;
        public volatile int ActiveLayout;
        public int TemplateCount;
        public float TemplateAspect = 1f;
        public int ArrangedCount;
        public int HiddenCount;
        public int CanUndo;
        public int AppliedPattern = -1;
        public int ReflowCount;
        public static float[] TemplateXY = new float[ArrangeLayout.MaxTemplatePoints * 2];
        public static string Message = string.Empty;

        private static readonly BindingFlags Private = BindingFlags.Instance | BindingFlags.NonPublic;
        private static readonly FieldInfo SlotsField =
            typeof(CatSpawnManager).GetField("_slots", Private);
        private static readonly FieldInfo SettingsField =
            typeof(CatSpawnManager).GetField("_settings", Private);
        private static readonly FieldInfo DepthField =
            typeof(CatSpawnManager).GetField("_catDepth", Private);
        private static readonly FieldInfo PreviewingField =
            typeof(CatSpawnManager).GetField("_previewing", Private);

        // Committed active formation (isolated from Python staging fields).
        private static int _activePattern = -1;
        private static int _activeSize = ArrangeLayout.SizeNormal;
        private static bool _activeIncludeMain;
        private static float[] _activeTemplateXY;
        private static int _activeTemplateCount;
        private static float _activeTemplateAspect = 1f;

        private sealed class CatEntry
        {
            public ISlotOccupant Occupant;
            public ulong SteamId;
            public bool IsMain;
            public float X;
            public float Y;
        }

        private sealed class SavedState
        {
            public ulong LobbyId;
            public bool HasMain;
            public Vector2 MainPos;
            public int MainRot;
            public bool MainFlipped;
            public Dictionary<ulong, Vector2> Positions;
            public Dictionary<ulong, int> Rotations;
            public Dictionary<ulong, bool> Flips;
        }

        private static SavedState _undo;
        private static int _watchGeneration;
        private static ulong _lastAppliedSig;

        public static void Initialize()
        {
            if (Instance != null)
                return;
            if (TemplateXY == null || TemplateXY.Length < ArrangeLayout.MaxTemplatePoints * 2)
                TemplateXY = new float[ArrangeLayout.MaxTemplatePoints * 2];
            _templatePin = GCHandle.Alloc(TemplateXY, GCHandleType.Pinned);
            CatArrangerV1 receiver = new CatArrangerV1();
            _pin = GCHandle.Alloc(receiver, GCHandleType.Pinned);
            Instance = receiver;
        }

        private static ulong CurrentLobbyId()
        {
            return LobbyData.Current.IsValid ? LobbyData.Current.SteamId.m_SteamID : 0ul;
        }

        private static ArrangeBounds ReadBounds()
        {
            float scale = 1f;
            if (SettingsManager.Instance != null && SettingsManager.Instance.CatScaleSetting != null)
            {
                float factor = SettingsManager.Instance.CatScaleSetting.GetRealScaleFactor();
                if (factor > 0.01f)
                    scale = factor;
            }
            ArrangeBounds b;
            b.XMin = SpawnGeometry.XMin;
            b.XMax = SpawnGeometry.XMax;
            b.YMin = SpawnGeometry.YMin;
            b.YMax = SpawnGeometry.YMax;
            b.ScaleFactor = scale;
            b.CatWidth = SpawnGeometry.CatWidth;
            b.Inset = SpawnGeometry.Inset;
            return b;
        }

        private static List<CatEntry> CollectVisibleTeammates(out int hiddenCount)
        {
            hiddenCount = 0;
            List<CatEntry> list = new List<CatEntry>();
            if (MultiplayerLobbyReferences.GameplayInstances == null)
                return list;
            foreach (KeyValuePair<UserData, LobbyMemberInstance> pair in MultiplayerLobbyReferences.GameplayInstances)
            {
                LobbyMemberInstance cat = pair.Value;
                if (cat == null || cat.cat == null || cat.Rotator == null)
                    continue;
                if (cat.IsHidden)
                {
                    ++hiddenCount;
                    continue;
                }
                Vector2 pos = cat.Pos;
                list.Add(new CatEntry
                {
                    Occupant = cat,
                    SteamId = pair.Key.id.m_SteamID,
                    IsMain = false,
                    X = pos.x,
                    Y = pos.y,
                });
            }
            return list;
        }

        private static ulong ComputeSignature(ulong lobbyId, List<CatEntry> teammates, ArrangeBounds b)
        {
            ulong hash = 14695981039346656037ul;
            hash = Mix(hash, lobbyId);
            hash = Mix(hash, (ulong)teammates.Count);
            ulong xorIds = 0ul;
            ulong sumIds = 0ul;
            for (int i = 0; i < teammates.Count; ++i)
            {
                ulong sid = teammates[i].SteamId;
                xorIds ^= sid;
                sumIds += sid * 2654435761ul;
            }
            hash = Mix(hash, xorIds);
            hash = Mix(hash, sumIds);
            hash = Mix(hash, (ulong)(int)Math.Round(b.XMin));
            hash = Mix(hash, (ulong)(int)Math.Round(b.XMax));
            hash = Mix(hash, (ulong)(int)Math.Round(b.YMin));
            hash = Mix(hash, (ulong)(int)Math.Round(b.YMax));
            hash = Mix(hash, (ulong)(int)Math.Round(b.ScaleFactor * 1000f));
            return hash == 0ul ? 1ul : hash;
        }

        private static ulong Mix(ulong hash, ulong value)
        {
            hash ^= value;
            hash *= 1099511628211ul;
            return hash;
        }

        private static void SortEntries(List<CatEntry> entries)
        {
            // Stable SteamId order ensures smooth, minimal-churn reflows when members join or leave.
            entries.Sort(delegate(CatEntry a, CatEntry b)
            {
                if (a.IsMain != b.IsMain)
                    return a.IsMain ? 1 : -1;
                return a.SteamId.CompareTo(b.SteamId);
            });
        }

        private static void ApplyPlacement(ISlotOccupant occupant, ArrangePlacement target)
        {
            int normalizedRot = ((target.RotationState % 4) + 4) % 4;
            Vector2 safe = SpawnGeometry.KeepCatOnScreen(new Vector2(target.X, target.Y), normalizedRot);
            // Set rotation BEFORE SetPos so MainCat.SlotSwing matches the target orientation.
            occupant.Rotator.RotationState = normalizedRot;
            if (target.FlipMode >= 0 && occupant.FlipVisuals != null)
                occupant.FlipVisuals.Flip(target.FlipMode != 0);
            occupant.SetPos(safe);
        }

        private static void SyncGameState(HashSet<ISlotOccupant> movedOccupants)
        {
            CatSpawnManager manager = CatSpawnManager.Instance;
            if (manager != null)
            {
                try
                {
                    if (PreviewingField != null && (bool)PreviewingField.GetValue(manager))
                        manager.HidePreviewCats();
                }
                catch { }
                try
                {
                    // Never clobber computed pattern slots or overwrite the user's SavedSlots.
                    // In Free/Random modes, update only existing slots of cats we actually moved.
                    CatSpawnSettings settings = SettingsField != null
                        ? SettingsField.GetValue(manager) as CatSpawnSettings
                        : null;
                    bool computesSlots = settings != null && settings.Pattern != null
                        && settings.Pattern.ComputesSlots;
                    if (!computesSlots && SlotsField != null && movedOccupants != null && movedOccupants.Count > 0)
                    {
                        List<CatSlot> existing = SlotsField.GetValue(manager) as List<CatSlot>;
                        if (existing != null)
                        {
                            for (int i = 0; i < existing.Count; ++i)
                            {
                                CatSlot slot = existing[i];
                                if (slot != null && slot.Occupant != null
                                    && movedOccupants.Contains(slot.Occupant)
                                    && slot.Occupant.Rotator != null)
                                {
                                    slot.Position = slot.Occupant.Pos;
                                    slot.RotationState = slot.Occupant.Rotator.RotationState;
                                }
                            }
                        }
                    }
                    if (DepthField != null)
                    {
                        CatDepthSorter sorter = DepthField.GetValue(manager) as CatDepthSorter;
                        if (sorter != null)
                            sorter.Sort(1);
                    }
                }
                catch { }
            }
            if (OnDemandRenderHelper.Instance != null)
                OnDemandRenderHelper.Instance.ResumeRenderingForDuration(0.35f);
        }

        private void PublishResult(int state, int arranged, int hidden, int canUndo,
            int appliedPattern, int reflowCount, string message)
        {
            ArrangedCount = arranged;
            HiddenCount = hidden;
            CanUndo = canUndo;
            AppliedPattern = appliedPattern;
            ReflowCount = reflowCount;
            Message = message ?? string.Empty;
            State = state;
            Serial = Serial + 1;
        }

        private void StartWatcherIfNeeded()
        {
            if (AutoReflow == 0 || ActiveLayout == 0 || _activePattern < 0)
            {
                ++_watchGeneration;
                return;
            }
            MonoBehaviour host = (MonoBehaviour)CatSpawnManager.Instance ?? (MonoBehaviour)SteamMultiplayer.Instance;
            if (host == null || !host.isActiveAndEnabled)
                return;
            int generation = ++_watchGeneration;
            host.StartCoroutine(WatchRoster(generation));
        }

        private IEnumerator WatchRoster(int generation)
        {
            WaitForSeconds wait = new WaitForSeconds(0.4f);
            ulong pendingSig = 0ul;
            float pendingSince = 0f;
            while (generation == _watchGeneration && AutoReflow != 0 && ActiveLayout != 0)
            {
                yield return wait;
                if (generation != _watchGeneration || AutoReflow == 0 || ActiveLayout == 0)
                    yield break;
                try
                {
                    if (SettingsManager.Instance == null || SettingsManager.Instance.CatScaleSetting == null)
                        continue;
                    ulong lobby = CurrentLobbyId();
                    if (lobby == 0ul || (CatSpawnManager.Instance != null && !CatSpawnManager.Instance.InitialSpawnDone))
                    {
                        pendingSig = 0ul;
                        _lastAppliedSig = 0ul;
                        continue;
                    }
                    int hidden;
                    List<CatEntry> teammates = CollectVisibleTeammates(out hidden);
                    if (teammates.Count == 0 && !_activeIncludeMain)
                    {
                        pendingSig = 0ul;
                        _lastAppliedSig = 0ul;
                        continue;
                    }
                    ArrangeBounds bounds = ReadBounds();
                    ulong sig = ComputeSignature(lobby, teammates, bounds);
                    if (sig == _lastAppliedSig)
                    {
                        pendingSig = 0ul;
                        continue;
                    }
                    if (sig != pendingSig)
                    {
                        pendingSig = sig;
                        pendingSince = Time.realtimeSinceStartup;
                        continue;
                    }
                    if (Time.realtimeSinceStartup - pendingSince < 0.5f)
                        continue;
                    pendingSig = 0ul;
                    ExecuteLayout(true);
                }
                catch
                {
                    pendingSig = 0ul;
                }
            }
        }

        private void ExecuteLayout(bool isAutoReflow)
        {
            int prevCanUndo = CanUndo;
            int prevApplied = AppliedPattern;
            int prevReflow = ReflowCount;
            try
            {
                if (SettingsManager.Instance == null || SettingsManager.Instance.CatScaleSetting == null)
                {
                    if (!isAutoReflow)
                        PublishResult(Blocked, 0, 0, prevCanUndo, prevApplied, prevReflow, "game_not_ready");
                    return;
                }
                ulong lobby = CurrentLobbyId();
                if (lobby != 0ul && CatSpawnManager.Instance != null
                    && !CatSpawnManager.Instance.InitialSpawnDone)
                {
                    if (!isAutoReflow)
                        PublishResult(Blocked, 0, 0, prevCanUndo, prevApplied, prevReflow, "lobby_loading");
                    return;
                }

                int pattern;
                int size;
                bool includeMain;
                float[] templateXY;
                int templateCount;
                float templateAspect;

                if (isAutoReflow)
                {
                    if (_activePattern < 0)
                        return;
                    pattern = _activePattern;
                    size = _activeSize;
                    includeMain = _activeIncludeMain;
                    templateXY = _activeTemplateXY;
                    templateCount = _activeTemplateCount;
                    templateAspect = _activeTemplateAspect;
                }
                else
                {
                    pattern = Pattern;
                    size = Size;
                    includeMain = IncludeMainCat != 0;
                    templateXY = TemplateXY;
                    templateCount = TemplateCount;
                    templateAspect = TemplateAspect;
                }

                if (pattern < 0 || pattern > ArrangeLayout.MaxPattern)
                {
                    if (!isAutoReflow)
                        PublishResult(Failed, 0, 0, prevCanUndo, prevApplied, prevReflow, "invalid_pattern");
                    return;
                }
                if (size < ArrangeLayout.SizeCompact || size > ArrangeLayout.SizeFull)
                    size = ArrangeLayout.SizeNormal;
                if (pattern == ArrangeLayout.PatternText && templateCount <= 0)
                {
                    if (!isAutoReflow)
                        PublishResult(Failed, 0, 0, prevCanUndo, prevApplied, prevReflow, "empty_text");
                    return;
                }

                int hidden;
                List<CatEntry> teammates = CollectVisibleTeammates(out hidden);

                MainCat mainCat = MainCat.Instance;
                bool mainValid = mainCat != null && mainCat.Rotator != null;
                bool mainAsVip = includeMain && mainValid && ArrangeLayout.UsesMainCenter(pattern);
                bool mainInLineup = includeMain && mainValid && !mainAsVip;

                if (teammates.Count == 0 && !(includeMain && mainValid))
                {
                    if (!isAutoReflow)
                        PublishResult(Empty, 0, hidden, prevCanUndo, prevApplied, prevReflow,
                            hidden > 0 ? "all_hidden" : "no_cats");
                    return;
                }

                ArrangeBounds bounds = ReadBounds();
                SortEntries(teammates);

                // Capture or merge undo snapshot (auto-reflow preserves original positions in the same lobby).
                SavedState saved = (isAutoReflow && _undo != null && _undo.LobbyId == lobby)
                    ? _undo
                    : new SavedState
                    {
                        LobbyId = lobby,
                        HasMain = false,
                        Positions = new Dictionary<ulong, Vector2>(),
                        Rotations = new Dictionary<ulong, int>(),
                        Flips = new Dictionary<ulong, bool>(),
                    };
                if ((mainAsVip || mainInLineup) && !saved.HasMain)
                {
                    saved.HasMain = true;
                    saved.MainPos = mainCat.Pos;
                    saved.MainRot = mainCat.Rotator.RotationState;
                    saved.MainFlipped = mainCat.FlipVisuals != null && mainCat.FlipVisuals.IsFlipped;
                }
                for (int i = 0; i < teammates.Count; ++i)
                {
                    CatEntry entry = teammates[i];
                    if (!saved.Positions.ContainsKey(entry.SteamId))
                    {
                        saved.Positions[entry.SteamId] = entry.Occupant.Pos;
                        saved.Rotations[entry.SteamId] = entry.Occupant.Rotator.RotationState;
                        saved.Flips[entry.SteamId] = entry.Occupant.FlipVisuals != null
                            && entry.Occupant.FlipVisuals.IsFlipped;
                    }
                }

                // Commit active configuration only after validation & participant check succeed.
                if (!isAutoReflow)
                {
                    _activePattern = pattern;
                    _activeSize = size;
                    _activeIncludeMain = includeMain;
                    if (pattern == ArrangeLayout.PatternText && templateXY != null && templateCount > 0)
                    {
                        int usable = Math.Min(templateCount,
                            Math.Min(ArrangeLayout.MaxTemplatePoints, templateXY.Length / 2));
                        float[] copy = new float[usable * 2];
                        Array.Copy(templateXY, copy, usable * 2);
                        _activeTemplateXY = copy;
                        _activeTemplateCount = usable;
                        _activeTemplateAspect = templateAspect;
                        templateXY = copy;
                        templateCount = usable;
                    }
                    else
                    {
                        _activeTemplateXY = null;
                        _activeTemplateCount = 0;
                        _activeTemplateAspect = 1f;
                    }
                }

                HashSet<ISlotOccupant> movedOccupants = new HashSet<ISlotOccupant>();
                int moved = 0;
                bool movedMain = false;

                if (mainAsVip)
                {
                    ArrangePlacement vip = ArrangeLayout.ComputeMainVipPlacement(pattern, size, bounds);
                    ApplyPlacement(mainCat, vip);
                    movedOccupants.Add(mainCat);
                    ++moved;
                    movedMain = true;
                }

                List<CatEntry> lineup = new List<CatEntry>(teammates.Count + (mainInLineup ? 1 : 0));
                for (int i = 0; i < teammates.Count; ++i)
                    lineup.Add(teammates[i]);
                if (mainInLineup)
                {
                    Vector2 mp = mainCat.Pos;
                    CatEntry mainEntry = new CatEntry
                    {
                        Occupant = mainCat,
                        SteamId = 0ul,
                        IsMain = true,
                        X = mp.x,
                        Y = mp.y,
                    };
                    if (pattern == ArrangeLayout.PatternPyramid)
                        lineup.Add(mainEntry);
                    else
                        lineup.Insert(lineup.Count / 2, mainEntry);
                }

                if (lineup.Count > 0)
                {
                    bool mainHighlight = mainAsVip || (pattern == ArrangeLayout.PatternPyramid && mainInLineup);
                    ArrangePlacement[] placements = ArrangeLayout.ComputeSlots(
                        pattern, size, bounds, lineup.Count, mainHighlight,
                        templateXY, templateCount, templateAspect);
                    for (int i = 0; i < lineup.Count; ++i)
                    {
                        ApplyPlacement(lineup[i].Occupant, placements[i]);
                        movedOccupants.Add(lineup[i].Occupant);
                        ++moved;
                        if (lineup[i].IsMain)
                            movedMain = true;
                    }
                }

                if (movedMain)
                    PlayerPrefs.Save();

                _undo = saved;
                ActiveLayout = 1;
                _lastAppliedSig = lobby != 0ul ? ComputeSignature(lobby, teammates, bounds) : 0ul;
                SyncGameState(movedOccupants);
                int nextReflow = isAutoReflow ? prevReflow + 1 : prevReflow;
                PublishResult(Success, moved, hidden, 1, pattern, nextReflow,
                    isAutoReflow ? "reflowed" : "arranged");

                if (!isAutoReflow)
                    StartWatcherIfNeeded();
            }
            catch (Exception error)
            {
                if (!isAutoReflow)
                    PublishResult(Failed, 0, 0, prevCanUndo, prevApplied, prevReflow,
                        error.GetType().Name + ": " + error.Message);
            }
        }

        public void Run()
        {
            ExecuteLayout(false);
        }

        public void SyncAuto()
        {
            StartWatcherIfNeeded();
            Serial = Serial + 1;
        }

        public void Undo()
        {
            int prevReflow = ReflowCount;
            ActiveLayout = 0;
            _activePattern = -1;
            ++_watchGeneration;
            _lastAppliedSig = 0ul;
            try
            {
                SavedState saved = _undo;
                if (saved == null)
                {
                    PublishResult(Empty, 0, 0, 0, -1, prevReflow, "nothing_to_undo");
                    return;
                }
                ulong lobby = CurrentLobbyId();
                if (saved.LobbyId != lobby)
                {
                    _undo = null;
                    PublishResult(Empty, 0, 0, 0, -1, prevReflow, "lobby_changed");
                    return;
                }
                HashSet<ISlotOccupant> movedOccupants = new HashSet<ISlotOccupant>();
                int restored = 0;
                if (saved.HasMain && MainCat.Instance != null && MainCat.Instance.Rotator != null)
                {
                    ApplyPlacement(MainCat.Instance, new ArrangePlacement
                    {
                        X = saved.MainPos.x,
                        Y = saved.MainPos.y,
                        RotationState = saved.MainRot,
                        FlipMode = saved.MainFlipped ? 1 : 0,
                    });
                    PlayerPrefs.Save();
                    movedOccupants.Add(MainCat.Instance);
                    ++restored;
                }
                if (MultiplayerLobbyReferences.GameplayInstances != null)
                {
                    foreach (KeyValuePair<UserData, LobbyMemberInstance> pair in MultiplayerLobbyReferences.GameplayInstances)
                    {
                        LobbyMemberInstance cat = pair.Value;
                        if (cat == null || cat.cat == null || cat.Rotator == null)
                            continue;
                        ulong sid = pair.Key.id.m_SteamID;
                        Vector2 prevPos;
                        int prevRot;
                        bool prevFlip;
                        if (!saved.Positions.TryGetValue(sid, out prevPos)
                            || !saved.Rotations.TryGetValue(sid, out prevRot)
                            || !saved.Flips.TryGetValue(sid, out prevFlip))
                            continue;
                        if (cat.IsHidden)
                        {
                            // Restore cached pose without exposing hidden cats.
                            string idStr = cat.steamUserData != null
                                ? cat.steamUserData.Data.IdStr
                                : sid.ToString();
                            PlayerDataCache.SetPos(idStr, prevPos);
                            PlayerDataCache.SetRot(idStr, prevRot);
                            PlayerDataCache.SetFlipped(idStr, prevFlip);
                            ++restored;
                        }
                        else
                        {
                            ApplyPlacement(cat, new ArrangePlacement
                            {
                                X = prevPos.x,
                                Y = prevPos.y,
                                RotationState = prevRot,
                                FlipMode = prevFlip ? 1 : 0,
                            });
                            movedOccupants.Add(cat);
                            ++restored;
                        }
                    }
                }
                _undo = null;
                if (restored == 0)
                {
                    PublishResult(Empty, 0, 0, 0, -1, prevReflow, "nothing_to_undo");
                    return;
                }
                SyncGameState(movedOccupants);
                PublishResult(Success, restored, 0, 0, -1, prevReflow, "restored");
            }
            catch (Exception error)
            {
                PublishResult(Failed, 0, 0, 0, -1, prevReflow,
                    error.GetType().Name + ": " + error.Message);
            }
        }
    }
}

#if BONGO_STRIPPED_CORELIB
namespace System.Runtime.InteropServices
{
    [AttributeUsage(AttributeTargets.Class)]
    internal sealed class StructLayoutAttribute : Attribute
    {
        public StructLayoutAttribute(LayoutKind layoutKind) { }
    }
}
#endif
