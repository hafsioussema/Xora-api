"""
Pattern Detection Service
Detects classic chart patterns from OHLCV candles:
- Head and Shoulders (bearish)
- Inverse Head and Shoulders (bullish)
- Symmetrical Triangle
- Double Top (bearish)
- Double Bottom (bullish)

The output is frontend-friendly and includes key points to draw overlays.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


@dataclass
class Extremum:
    idx: int
    kind: str  # "peak" | "trough"
    price: float


class PatternDetectionService:
    def __init__(self) -> None:
        pass

    def detect_patterns(
        self,
        candles: list[dict[str, Any]],
        lookback: int = 180,
        min_separation: int = 4,
    ) -> dict[str, Any]:
        series = self._normalize_candles(candles)
        if len(series) < 30:
            return {
                "status": "ok",
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "candles_analyzed": len(series),
                "patterns": [],
            }

        if lookback > 0 and len(series) > lookback:
            series = series[-lookback:]

        extrema = self._find_local_extrema(series, window=2)

        patterns: list[dict[str, Any]] = []
        patterns.extend(self._detect_head_shoulders(series, extrema, min_separation=min_separation))
        patterns.extend(self._detect_double_tops(series, extrema, min_separation=min_separation))
        patterns.extend(self._detect_double_bottoms(series, extrema, min_separation=min_separation))

        triangle = self._detect_symmetrical_triangle(series)
        if triangle:
            patterns.append(triangle)

        # Keep strongest patterns first and deduplicate by type + end index proximity.
        patterns.sort(key=lambda p: p.get("confidence", 0.0), reverse=True)
        deduped: list[dict[str, Any]] = []
        seen: list[tuple[str, int]] = []
        for p in patterns:
            key = (str(p.get("type")), int(p.get("end_index", -1)))
            is_near_duplicate = any(k[0] == key[0] and abs(k[1] - key[1]) <= 3 for k in seen)
            if is_near_duplicate:
                continue
            deduped.append(p)
            seen.append(key)

        return {
            "status": "ok",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "candles_analyzed": len(series),
            "patterns": deduped[:8],
        }

    def _normalize_candles(self, candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
        normalized: list[dict[str, Any]] = []
        for row in candles:
            ts = row.get("timestamp")
            if isinstance(ts, datetime):
                dt = ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
                timestamp_iso = dt.astimezone(timezone.utc).isoformat()
                timestamp_ms = int(dt.timestamp() * 1000)
            elif isinstance(ts, (int, float)):
                timestamp_ms = int(ts)
                timestamp_iso = datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc).isoformat()
            elif isinstance(ts, str):
                raw = ts.replace("Z", "+00:00")
                try:
                    dt = datetime.fromisoformat(raw)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    timestamp_ms = int(dt.timestamp() * 1000)
                    timestamp_iso = dt.astimezone(timezone.utc).isoformat()
                except Exception as _exc:
                    pass  # nosec - intentionally swallowed
                    continue
            else:
                continue

            try:
                high = float(row.get("high"))
                low = float(row.get("low"))
                close = float(row.get("close"))
            except Exception as _exc:
                pass  # nosec - intentionally swallowed
                continue

            if high <= 0 or low <= 0 or close <= 0:
                continue

            normalized.append(
                {
                    "timestamp_ms": timestamp_ms,
                    "timestamp": timestamp_iso,
                    "high": high,
                    "low": low,
                    "close": close,
                }
            )

        normalized.sort(key=lambda c: c["timestamp_ms"])
        return normalized

    def _find_local_extrema(self, series: list[dict[str, Any]], window: int = 2) -> list[Extremum]:
        extrema: list[Extremum] = []
        n = len(series)
        for i in range(window, n - window):
            high = series[i]["high"]
            low = series[i]["low"]

            left_highs = [series[j]["high"] for j in range(i - window, i)]
            right_highs = [series[j]["high"] for j in range(i + 1, i + 1 + window)]
            left_lows = [series[j]["low"] for j in range(i - window, i)]
            right_lows = [series[j]["low"] for j in range(i + 1, i + 1 + window)]

            if high >= max(left_highs) and high >= max(right_highs):
                extrema.append(Extremum(idx=i, kind="peak", price=high))
            if low <= min(left_lows) and low <= min(right_lows):
                extrema.append(Extremum(idx=i, kind="trough", price=low))

        extrema.sort(key=lambda e: e.idx)
        return extrema

    def _detect_head_shoulders(
        self,
        series: list[dict[str, Any]],
        extrema: list[Extremum],
        min_separation: int,
    ) -> list[dict[str, Any]]:
        peaks = [e for e in extrema if e.kind == "peak"]
        troughs = [e for e in extrema if e.kind == "trough"]
        found: list[dict[str, Any]] = []

        for i in range(len(peaks) - 2):
            p1, p2, p3 = peaks[i], peaks[i + 1], peaks[i + 2]
            if not (p1.idx + min_separation <= p2.idx <= p3.idx - min_separation):
                continue

            if not (p2.price > p1.price and p2.price > p3.price):
                continue

            shoulder_diff = abs(p1.price - p3.price) / max(p1.price, p3.price)
            if shoulder_diff > 0.06:
                continue

            # Head should be materially higher than shoulders.
            avg_shoulder = (p1.price + p3.price) / 2
            if (p2.price - avg_shoulder) / max(avg_shoulder, 1e-9) < 0.03:
                continue

            between12 = [t for t in troughs if p1.idx < t.idx < p2.idx]
            between23 = [t for t in troughs if p2.idx < t.idx < p3.idx]
            if not between12 or not between23:
                continue

            t1 = min(between12, key=lambda t: t.price)
            t2 = min(between23, key=lambda t: t.price)
            neckline = (t1.price + t2.price) / 2

            confidence = 0.65
            confidence += min(0.2, (p2.price - avg_shoulder) / max(avg_shoulder, 1e-9))
            confidence += max(0.0, 0.1 - shoulder_diff)
            confidence = float(max(0.0, min(0.95, confidence)))

            found.append(
                {
                    "id": f"hs_{p3.idx}",
                    "type": "head_shoulders",
                    "name": "Head and Shoulders",
                    "direction": "bearish",
                    "confidence": round(confidence, 4),
                    "start_index": p1.idx,
                    "end_index": p3.idx,
                    "start_timestamp": series[p1.idx]["timestamp"],
                    "end_timestamp": series[p3.idx]["timestamp"],
                    "breakout_level": round(neckline, 8),
                    "invalidation_level": round(p3.price, 8),
                    "points": [
                        self._point("left_shoulder", p1, series),
                        self._point("head", p2, series),
                        self._point("right_shoulder", p3, series),
                        self._point("neckline_left", t1, series),
                        self._point("neckline_right", t2, series),
                    ],
                }
            )

            # Inverse H&S from troughs (bullish mirror).
            v1, v2, v3 = t1, min([t for t in troughs if t1.idx < t.idx < p3.idx], key=lambda t: t.price, default=t2), t2
            if v1.idx < v2.idx < v3.idx and v2.price < v1.price and v2.price < v3.price:
                shoulder_diff_inv = abs(v1.price - v3.price) / max(v1.price, v3.price)
                if shoulder_diff_inv <= 0.08:
                    neckline_inv = (p1.price + p3.price) / 2
                    confidence_inv = float(max(0.0, min(0.9, 0.58 + (0.1 - shoulder_diff_inv))))
                    found.append(
                        {
                            "id": f"ihs_{v3.idx}",
                            "type": "inverse_head_shoulders",
                            "name": "Inverse Head and Shoulders",
                            "direction": "bullish",
                            "confidence": round(confidence_inv, 4),
                            "start_index": v1.idx,
                            "end_index": v3.idx,
                            "start_timestamp": series[v1.idx]["timestamp"],
                            "end_timestamp": series[v3.idx]["timestamp"],
                            "breakout_level": round(neckline_inv, 8),
                            "invalidation_level": round(v3.price, 8),
                            "points": [
                                self._point("left_shoulder", v1, series),
                                self._point("head", v2, series),
                                self._point("right_shoulder", v3, series),
                                self._point("neckline_left", p1, series),
                                self._point("neckline_right", p3, series),
                            ],
                        }
                    )

        return found

    def _detect_double_tops(
        self,
        series: list[dict[str, Any]],
        extrema: list[Extremum],
        min_separation: int,
    ) -> list[dict[str, Any]]:
        peaks = [e for e in extrema if e.kind == "peak"]
        troughs = [e for e in extrema if e.kind == "trough"]
        found: list[dict[str, Any]] = []

        for i in range(len(peaks) - 1):
            p1, p2 = peaks[i], peaks[i + 1]
            if p2.idx - p1.idx < min_separation:
                continue

            rel_diff = abs(p1.price - p2.price) / max(p1.price, p2.price)
            if rel_diff > 0.02:
                continue

            valley_candidates = [t for t in troughs if p1.idx < t.idx < p2.idx]
            if not valley_candidates:
                continue
            valley = min(valley_candidates, key=lambda t: t.price)

            pullback = (min(p1.price, p2.price) - valley.price) / max(min(p1.price, p2.price), 1e-9)
            if pullback < 0.015:
                continue

            confidence = float(max(0.0, min(0.92, 0.62 + (0.03 - rel_diff) + pullback)))
            found.append(
                {
                    "id": f"dt_{p2.idx}",
                    "type": "double_top",
                    "name": "Double Top",
                    "direction": "bearish",
                    "confidence": round(confidence, 4),
                    "start_index": p1.idx,
                    "end_index": p2.idx,
                    "start_timestamp": series[p1.idx]["timestamp"],
                    "end_timestamp": series[p2.idx]["timestamp"],
                    "breakout_level": round(valley.price, 8),
                    "invalidation_level": round(max(p1.price, p2.price), 8),
                    "points": [
                        self._point("top_1", p1, series),
                        self._point("valley", valley, series),
                        self._point("top_2", p2, series),
                    ],
                }
            )

        return found

    def _detect_double_bottoms(
        self,
        series: list[dict[str, Any]],
        extrema: list[Extremum],
        min_separation: int,
    ) -> list[dict[str, Any]]:
        troughs = [e for e in extrema if e.kind == "trough"]
        peaks = [e for e in extrema if e.kind == "peak"]
        found: list[dict[str, Any]] = []

        for i in range(len(troughs) - 1):
            t1, t2 = troughs[i], troughs[i + 1]
            if t2.idx - t1.idx < min_separation:
                continue

            rel_diff = abs(t1.price - t2.price) / max(t1.price, t2.price)
            if rel_diff > 0.025:
                continue

            peak_candidates = [p for p in peaks if t1.idx < p.idx < t2.idx]
            if not peak_candidates:
                continue
            peak = max(peak_candidates, key=lambda p: p.price)

            rebound = (peak.price - max(t1.price, t2.price)) / max(peak.price, 1e-9)
            if rebound < 0.015:
                continue

            confidence = float(max(0.0, min(0.92, 0.6 + (0.03 - rel_diff) + rebound)))
            found.append(
                {
                    "id": f"db_{t2.idx}",
                    "type": "double_bottom",
                    "name": "Double Bottom",
                    "direction": "bullish",
                    "confidence": round(confidence, 4),
                    "start_index": t1.idx,
                    "end_index": t2.idx,
                    "start_timestamp": series[t1.idx]["timestamp"],
                    "end_timestamp": series[t2.idx]["timestamp"],
                    "breakout_level": round(peak.price, 8),
                    "invalidation_level": round(min(t1.price, t2.price), 8),
                    "points": [
                        self._point("bottom_1", t1, series),
                        self._point("peak", peak, series),
                        self._point("bottom_2", t2, series),
                    ],
                }
            )

        return found

    def _detect_symmetrical_triangle(self, series: list[dict[str, Any]]) -> dict[str, Any] | None:
        if len(series) < 40:
            return None

        window = series[-60:] if len(series) >= 60 else series
        highs = [float(c["high"]) for c in window]
        lows = [float(c["low"]) for c in window]

        x = list(range(len(window)))
        high_slope, high_intercept = self._linear_regression(x, highs)
        low_slope, low_intercept = self._linear_regression(x, lows)

        # Symmetrical triangle: descending highs + ascending lows.
        if not (high_slope < 0 and low_slope > 0):
            return None

        # Apex should be in a plausible future range and lines converging.
        slope_gap = low_slope - high_slope
        if slope_gap <= 0:
            return None

        start_spread = highs[0] - lows[0]
        end_spread = highs[-1] - lows[-1]
        if start_spread <= 0 or end_spread <= 0:
            return None
        if end_spread / start_spread > 0.85:
            return None

        apex_x = (high_intercept - low_intercept) / slope_gap
        if apex_x < len(window) * 0.6 or apex_x > len(window) * 1.8:
            return None

        confidence = float(max(0.0, min(0.9, 0.55 + (1.0 - end_spread / start_spread) * 0.4)))

        start_idx_global = len(series) - len(window)
        end_idx_global = len(series) - 1

        top_start = high_intercept
        top_end = high_slope * (len(window) - 1) + high_intercept
        bot_start = low_intercept
        bot_end = low_slope * (len(window) - 1) + low_intercept

        breakout_level = (top_end + bot_end) / 2

        return {
            "id": f"tri_{end_idx_global}",
            "type": "triangle_symmetrical",
            "name": "Symmetrical Triangle",
            "direction": "neutral",
            "confidence": round(confidence, 4),
            "start_index": start_idx_global,
            "end_index": end_idx_global,
            "start_timestamp": series[start_idx_global]["timestamp"],
            "end_timestamp": series[end_idx_global]["timestamp"],
            "breakout_level": round(breakout_level, 8),
            "invalidation_level": round(bot_end, 8),
            "points": [
                {
                    "role": "upper_line_start",
                    "index": start_idx_global,
                    "timestamp": series[start_idx_global]["timestamp"],
                    "price": round(top_start, 8),
                },
                {
                    "role": "upper_line_end",
                    "index": end_idx_global,
                    "timestamp": series[end_idx_global]["timestamp"],
                    "price": round(top_end, 8),
                },
                {
                    "role": "lower_line_start",
                    "index": start_idx_global,
                    "timestamp": series[start_idx_global]["timestamp"],
                    "price": round(bot_start, 8),
                },
                {
                    "role": "lower_line_end",
                    "index": end_idx_global,
                    "timestamp": series[end_idx_global]["timestamp"],
                    "price": round(bot_end, 8),
                },
            ],
        }

    def _linear_regression(self, x: list[int], y: list[float]) -> tuple[float, float]:
        n = len(x)
        if n == 0:
            return 0.0, 0.0

        x_mean = sum(x) / n
        y_mean = sum(y) / n

        num = 0.0
        den = 0.0
        for xi, yi in zip(x, y):
            dx = xi - x_mean
            num += dx * (yi - y_mean)
            den += dx * dx

        if den == 0:
            return 0.0, y_mean

        slope = num / den
        intercept = y_mean - slope * x_mean
        return slope, intercept

    def _point(self, role: str, ext: Extremum, series: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "role": role,
            "index": ext.idx,
            "timestamp": series[ext.idx]["timestamp"],
            "price": round(ext.price, 8),
        }
