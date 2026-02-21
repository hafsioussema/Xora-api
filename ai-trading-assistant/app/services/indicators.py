"""
Pure-Python technical indicator computations.
No external dependencies (pandas, ta-lib) required.

Each function takes raw lists (closes, volumes, etc.) and returns
computed values. Designed for use with the Feature Engineering service.
"""
import math
from datetime import datetime


# ─────────────────────────────────────────────────────────────
#  RSI — Relative Strength Index
# ─────────────────────────────────────────────────────────────

def compute_rsi(closes: list[float], period: int = 14) -> float | None:
    """
    Compute RSI using Wilder's smoothing method.
    Returns a value between 0 and 100, or None if insufficient data.
    """
    if len(closes) < period + 1:
        return None

    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]

    # Seed: simple average of first `period` changes
    gains = [max(d, 0) for d in deltas[:period]]
    losses = [-min(d, 0) for d in deltas[:period]]
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    # Wilder's smoothed moving average for remaining deltas
    for d in deltas[period:]:
        avg_gain = (avg_gain * (period - 1) + max(d, 0)) / period
        avg_loss = (avg_loss * (period - 1) + (-min(d, 0))) / period

    if avg_loss == 0:
        return 100.0

    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 4)


# ─────────────────────────────────────────────────────────────
#  MACD — Moving Average Convergence Divergence
# ─────────────────────────────────────────────────────────────

def _ema(values: list[float], period: int) -> list[float]:
    """Compute exponential moving average series."""
    if not values or len(values) < period:
        return []

    multiplier = 2.0 / (period + 1)
    ema_vals = [sum(values[:period]) / period]  # seed with SMA

    for val in values[period:]:
        ema_vals.append((val - ema_vals[-1]) * multiplier + ema_vals[-1])

    return ema_vals


def compute_macd(
    closes: list[float],
    fast: int = 12,
    slow: int = 26,
    signal_period: int = 9,
) -> dict[str, float | None]:
    """
    Compute MACD line, signal line, and histogram.
    Returns dict with macd_line, macd_signal, macd_histogram.
    """
    if len(closes) < slow + signal_period:
        return {"macd_line": None, "macd_signal": None, "macd_histogram": None}

    ema_fast = _ema(closes, fast)
    ema_slow = _ema(closes, slow)

    # Align: EMA fast starts at index `fast`, EMA slow at index `slow`
    # So we need to trim EMA fast to match EMA slow's length
    offset = slow - fast
    if offset > len(ema_fast):
        return {"macd_line": None, "macd_signal": None, "macd_histogram": None}

    ema_fast_aligned = ema_fast[offset:]
    min_len = min(len(ema_fast_aligned), len(ema_slow))
    ema_fast_aligned = ema_fast_aligned[:min_len]
    ema_slow_trimmed = ema_slow[:min_len]

    macd_line_series = [f - s for f, s in zip(ema_fast_aligned, ema_slow_trimmed)]

    if len(macd_line_series) < signal_period:
        return {"macd_line": None, "macd_signal": None, "macd_histogram": None}

    signal_series = _ema(macd_line_series, signal_period)

    macd_val = macd_line_series[-1] if macd_line_series else None
    signal_val = signal_series[-1] if signal_series else None
    histogram = (macd_val - signal_val) if macd_val is not None and signal_val is not None else None

    return {
        "macd_line": round(macd_val, 8) if macd_val is not None else None,
        "macd_signal": round(signal_val, 8) if signal_val is not None else None,
        "macd_histogram": round(histogram, 8) if histogram is not None else None,
    }


# ─────────────────────────────────────────────────────────────
#  Bollinger Bands
# ─────────────────────────────────────────────────────────────

def compute_bollinger(
    closes: list[float],
    period: int = 20,
    num_std: float = 2.0,
) -> dict[str, float | None]:
    """
    Compute Bollinger Bands: upper, middle (SMA), lower, width, %B.
    """
    if len(closes) < period:
        return {
            "bb_upper": None, "bb_middle": None, "bb_lower": None,
            "bb_width": None, "bb_percent_b": None,
        }

    window = closes[-period:]
    middle = sum(window) / period
    variance = sum((x - middle) ** 2 for x in window) / period
    std_dev = math.sqrt(variance)

    upper = middle + num_std * std_dev
    lower = middle - num_std * std_dev

    # Width: (upper - lower) / middle — normalized band width
    width = (upper - lower) / middle if middle != 0 else 0.0

    # %B: (close - lower) / (upper - lower) — position within bands
    current_close = closes[-1]
    band_range = upper - lower
    percent_b = (current_close - lower) / band_range if band_range != 0 else 0.5

    return {
        "bb_upper": round(upper, 8),
        "bb_middle": round(middle, 8),
        "bb_lower": round(lower, 8),
        "bb_width": round(width, 6),
        "bb_percent_b": round(percent_b, 4),
    }


# ─────────────────────────────────────────────────────────────
#  Volatility — Standard deviation of log returns
# ─────────────────────────────────────────────────────────────

def compute_volatility(closes: list[float], period: int = 20) -> float | None:
    """
    Compute annualized volatility as the std dev of log returns.
    Uses the last `period` closes.
    """
    if len(closes) < period + 1:
        return None

    window = closes[-(period + 1):]
    log_returns = []
    for i in range(1, len(window)):
        if window[i - 1] > 0 and window[i] > 0:
            log_returns.append(math.log(window[i] / window[i - 1]))

    if len(log_returns) < 2:
        return None

    mean = sum(log_returns) / len(log_returns)
    variance = sum((r - mean) ** 2 for r in log_returns) / (len(log_returns) - 1)
    return round(math.sqrt(variance), 8)


# ─────────────────────────────────────────────────────────────
#  Volume Features
# ─────────────────────────────────────────────────────────────

def compute_volume_features(
    volumes: list[float],
    sma_period: int = 20,
) -> dict[str, float | None]:
    """
    Compute volume-based features:
    - volume_ratio: current / SMA
    - volume_sma: simple moving average
    - volume_zscore: z-score relative to SMA window
    """
    if len(volumes) < sma_period:
        return {"volume_ratio": None, "volume_sma": None, "volume_zscore": None}

    window = volumes[-sma_period:]
    sma = sum(window) / sma_period
    current = volumes[-1]

    # Ratio
    ratio = current / sma if sma > 0 else 0.0

    # Z-score
    mean = sma
    variance = sum((v - mean) ** 2 for v in window) / sma_period
    std_dev = math.sqrt(variance) if variance > 0 else 1.0
    zscore = (current - mean) / std_dev

    return {
        "volume_ratio": round(ratio, 4),
        "volume_sma": round(sma, 2),
        "volume_zscore": round(zscore, 4),
    }


# ─────────────────────────────────────────────────────────────
#  Lag Features — Price returns over lookback windows
# ─────────────────────────────────────────────────────────────

def compute_lag_features(closes: list[float]) -> dict[str, float | None]:
    """
    Compute price returns and lagged close values.
    - return_1, return_3, return_7: percentage returns
    - close_lag_1, close_lag_3: previous close values
    """
    result: dict[str, float | None] = {
        "return_1": None, "return_3": None, "return_7": None,
        "close_lag_1": None, "close_lag_3": None,
    }

    if len(closes) < 2:
        return result

    current = closes[-1]

    # 1-period return
    if len(closes) >= 2 and closes[-2] != 0:
        result["return_1"] = round((current - closes[-2]) / closes[-2], 6)
        result["close_lag_1"] = round(closes[-2], 8)

    # 3-period return
    if len(closes) >= 4 and closes[-4] != 0:
        result["return_3"] = round((current - closes[-4]) / closes[-4], 6)
        result["close_lag_3"] = round(closes[-4], 8)

    # 7-period return
    if len(closes) >= 8 and closes[-8] != 0:
        result["return_7"] = round((current - closes[-8]) / closes[-8], 6)

    return result


# ─────────────────────────────────────────────────────────────
#  Time-Based Features — Cyclical encoding
# ─────────────────────────────────────────────────────────────

def compute_time_features(timestamp: datetime) -> dict[str, float]:
    """
    Encode time as cyclical features using sin/cos transformation.
    This lets ML models capture periodicity without discontinuities.

    Returns: hour_sin, hour_cos, dow_sin, dow_cos, is_weekend
    """
    hour = timestamp.hour + timestamp.minute / 60.0
    dow = timestamp.weekday()  # 0=Monday, 6=Sunday

    return {
        "hour_sin": round(math.sin(2 * math.pi * hour / 24.0), 6),
        "hour_cos": round(math.cos(2 * math.pi * hour / 24.0), 6),
        "dow_sin": round(math.sin(2 * math.pi * dow / 7.0), 6),
        "dow_cos": round(math.cos(2 * math.pi * dow / 7.0), 6),
        "is_weekend": 1.0 if dow >= 5 else 0.0,
    }
