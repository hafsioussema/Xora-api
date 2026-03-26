"""
Pandas-vectorized technical indicator computations.

Each function takes raw lists (closes, volumes, etc.), converts them to pandas Series,
and computes values efficiently. Designed for use with the Feature Engineering service.
"""
import math
from datetime import datetime
import pandas as pd
import numpy as np


# ─────────────────────────────────────────────────────────────
#  RSI — Relative Strength Index
# ─────────────────────────────────────────────────────────────

def compute_rsi(closes: list[float], period: int = 14) -> float | None:
    """
    Compute RSI using Wilder's smoothing method via pandas.
    Returns a value between 0 and 100, or None if insufficient data.
    """
    if len(closes) < period + 1:
        return None

    df = pd.Series(closes)
    delta = df.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    # Wilder's smoothing (EMA with alpha = 1/period)
    avg_gain = gain.ewm(alpha=1/period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1/period, adjust=False).mean()
    
    rs = avg_gain / avg_loss
    rsi = 100.0 - (100.0 / (1.0 + rs))
    
    val = rsi.iloc[-1]
    if pd.isna(val):
        return None
    return round(float(val), 4)

# ─────────────────────────────────────────────────────────────
#  MACD — Moving Average Convergence Divergence
# ─────────────────────────────────────────────────────────────

def compute_macd(
    closes: list[float],
    fast: int = 12,
    slow: int = 26,
    signal_period: int = 9,
) -> dict[str, float | None]:
    """
    Compute MACD line, signal line, and histogram using pandas.
    """
    if len(closes) < slow + signal_period:
        return {"macd_line": None, "macd_signal": None, "macd_histogram": None}

    df = pd.Series(closes)
    
    ema_fast = df.ewm(span=fast, adjust=False).mean()
    ema_slow = df.ewm(span=slow, adjust=False).mean()
    
    macd_line = ema_fast - ema_slow
    macd_signal = macd_line.ewm(span=signal_period, adjust=False).mean()
    macd_histogram = macd_line - macd_signal
    
    m_val = float(macd_line.iloc[-1])
    s_val = float(macd_signal.iloc[-1])
    h_val = float(macd_histogram.iloc[-1])

    if pd.isna(m_val) or pd.isna(s_val):
        return {"macd_line": None, "macd_signal": None, "macd_histogram": None}

    return {
        "macd_line": round(m_val, 8),
        "macd_signal": round(s_val, 8),
        "macd_histogram": round(h_val, 8),
    }

# ─────────────────────────────────────────────────────────────
#  Bollinger Bands
# ─────────────────────────────────────────────────────────────

def compute_bollinger(
    closes: list[float],
    period: int = 20,
    num_std: float = 2.0,
) -> dict[str, float | None]:
    if len(closes) < period:
        return {
            "bb_upper": None, "bb_middle": None, "bb_lower": None,
            "bb_width": None, "bb_percent_b": None,
        }

    df = pd.Series(closes)
    middle = df.rolling(window=period).mean()
    std_dev = df.rolling(window=period).std(ddof=0)

    upper = middle + num_std * std_dev
    lower = middle - num_std * std_dev
    
    width = (upper - lower) / middle
    band_range = upper - lower
    
    percent_b = np.where(band_range == 0, 0.5, (df - lower) / band_range)
    percent_b_series = pd.Series(percent_b, index=df.index)

    m = float(middle.iloc[-1])
    u = float(upper.iloc[-1])
    l = float(lower.iloc[-1])
    w = float(width.iloc[-1])
    pb = float(percent_b_series.iloc[-1])

    if pd.isna(m):
        return {
            "bb_upper": None, "bb_middle": None, "bb_lower": None,
            "bb_width": None, "bb_percent_b": None,
        }

    return {
        "bb_upper": round(u, 8),
        "bb_middle": round(m, 8),
        "bb_lower": round(l, 8),
        "bb_width": round(w, 6) if m != 0 else 0.0,
        "bb_percent_b": round(pb, 4),
    }

# ─────────────────────────────────────────────────────────────
#  Volatility — Standard deviation of log returns
# ─────────────────────────────────────────────────────────────

def compute_volatility(closes: list[float], period: int = 20) -> float | None:
    if len(closes) < period + 1:
        return None

    df = pd.Series(closes)
    # Filter zeros to avoid log(0) warnings
    df = df.replace(0, np.nan)
    log_returns = np.log(df / df.shift(1))
    
    vol = log_returns.rolling(window=period).std(ddof=1)
    
    v = vol.iloc[-1]
    if pd.isna(v):
        return None
    return round(float(v), 8)

# ─────────────────────────────────────────────────────────────
#  Volume Features
# ─────────────────────────────────────────────────────────────

def compute_volume_features(
    volumes: list[float],
    sma_period: int = 20,
) -> dict[str, float | None]:
    if len(volumes) < sma_period:
        return {"volume_ratio": None, "volume_sma": None, "volume_zscore": None}

    df = pd.Series(volumes)
    sma = df.rolling(window=sma_period).mean()
    std_dev = df.rolling(window=sma_period).std(ddof=0)
    std_dev = np.where(std_dev == 0, 1.0, std_dev)
    std_dev_series = pd.Series(std_dev, index=df.index)

    ratio = df / sma
    zscore = (df - sma) / std_dev_series
    
    r_val = float(ratio.iloc[-1])
    s_val = float(sma.iloc[-1])
    z_val = float(zscore.iloc[-1])

    if pd.isna(s_val):
        return {"volume_ratio": None, "volume_sma": None, "volume_zscore": None}

    return {
        "volume_ratio": round(r_val, 4) if s_val > 0 else 0.0,
        "volume_sma": round(s_val, 2),
        "volume_zscore": round(z_val, 4),
    }

# ─────────────────────────────────────────────────────────────
#  Lag Features
# ─────────────────────────────────────────────────────────────

def compute_lag_features(closes: list[float]) -> dict[str, float | None]:
    result: dict[str, float | None] = {
        "return_1": None, "return_3": None, "return_7": None,
        "close_lag_1": None, "close_lag_3": None,
    }

    if len(closes) < 2:
        return result

    df = pd.Series(closes)
    ret1 = df.pct_change(periods=1)
    ret3 = df.pct_change(periods=3)
    ret7 = df.pct_change(periods=7)
    lag1 = df.shift(1)
    lag3 = df.shift(3)

    if not pd.isna(ret1.iloc[-1]):
        result["return_1"] = round(float(ret1.iloc[-1]), 6)
        result["close_lag_1"] = round(float(lag1.iloc[-1]), 8)
    if len(df) >= 4 and not pd.isna(ret3.iloc[-1]):
        result["return_3"] = round(float(ret3.iloc[-1]), 6)
        result["close_lag_3"] = round(float(lag3.iloc[-1]), 8)
    if len(df) >= 8 and not pd.isna(ret7.iloc[-1]):
        result["return_7"] = round(float(ret7.iloc[-1]), 6)

    return result

# ─────────────────────────────────────────────────────────────
#  Time-Based Features
# ─────────────────────────────────────────────────────────────

def compute_time_features(timestamp: datetime) -> dict[str, float]:
    hour = timestamp.hour + timestamp.minute / 60.0
    dow = timestamp.weekday()

    return {
        "hour_sin": round(math.sin(2 * math.pi * hour / 24.0), 6),
        "hour_cos": round(math.cos(2 * math.pi * hour / 24.0), 6),
        "dow_sin": round(math.sin(2 * math.pi * dow / 7.0), 6),
        "dow_cos": round(math.cos(2 * math.pi * dow / 7.0), 6),
        "is_weekend": 1.0 if dow >= 5 else 0.0,
    }


# ─────────────────────────────────────────────────────────────
#  ATR — Average True Range
# ─────────────────────────────────────────────────────────────

def compute_atr(highs: list[float], lows: list[float], closes: list[float], period: int = 14) -> float | None:
    """
    Compute Average True Range (ATR) using pandas.
    """
    if len(closes) < period + 1 or len(highs) != len(closes) or len(lows) != len(closes):
        return None

    df_h = pd.Series(highs)
    df_l = pd.Series(lows)
    df_c = pd.Series(closes)

    tr1 = df_h - df_l
    tr2 = (df_h - df_c.shift(1)).abs()
    tr3 = (df_l - df_c.shift(1)).abs()
    
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    # Wilder's smoothing for ATR
    atr = tr.ewm(alpha=1/period, adjust=False).mean()
    
    val = atr.iloc[-1]
    if pd.isna(val):
        return None
    return round(float(val), 8)


# ─────────────────────────────────────────────────────────────
#  Stochastic Oscillator (K% and D%)
# ─────────────────────────────────────────────────────────────

def compute_stochastic(
    closes: list[float],
    highs: list[float],
    lows: list[float],
    period: int = 14,
    smooth_k: int = 3,
) -> dict[str, float | None]:
    """
    Compute Stochastic Oscillator (K% and D%).
    Ranges from 0 to 100.
    """
    if len(closes) < period or len(highs) != len(closes) or len(lows) != len(closes):
        return {"stoch_k": None, "stoch_d": None}

    df_h = pd.Series(highs)
    df_l = pd.Series(lows)
    df_c = pd.Series(closes)

    lowest_low = df_l.rolling(window=period).min()
    highest_high = df_h.rolling(window=period).max()
    
    k_raw = 100.0 * (df_c - lowest_low) / (highest_high - lowest_low)
    k_raw = pd.Series(k_raw).fillna(50.0)
    
    k = k_raw.rolling(window=smooth_k).mean()
    d = k.rolling(window=smooth_k).mean()
    
    k_val = float(k.iloc[-1])
    d_val = float(d.iloc[-1])
    
    if pd.isna(k_val) or pd.isna(d_val):
        return {"stoch_k": None, "stoch_d": None}
    
    return {
        "stoch_k": round(max(0.0, min(100.0, k_val)), 4),
        "stoch_d": round(max(0.0, min(100.0, d_val)), 4),
    }


# ─────────────────────────────────────────────────────────────
#  ROC — Rate of Change
# ─────────────────────────────────────────────────────────────

def compute_roc(closes: list[float], period: int = 12) -> float | None:
    """
    Compute Rate of Change (ROC) — momentum oscillator.
    ROC = ((Close - Close N periods ago) / Close N periods ago) * 100
    """
    if len(closes) < period + 1:
        return None

    df = pd.Series(closes)
    roc = ((df - df.shift(period)) / df.shift(period)) * 100.0
    
    val = roc.iloc[-1]
    if pd.isna(val):
        return None
    return round(float(val), 4)


# ─────────────────────────────────────────────────────────────
#  ADX — Average Directional Index (Trend Strength)
# ─────────────────────────────────────────────────────────────

def compute_adx(
    highs: list[float],
    lows: list[float],
    closes: list[float],
    period: int = 14,
) -> float | None:
    """
    Compute ADX (Average Directional Index) — measures trend strength (0-100).
    Does NOT indicate direction, only strength.
    """
    if len(closes) < period + 1 or len(highs) != len(closes) or len(lows) != len(closes):
        return None

    df_h = pd.Series(highs)
    df_l = pd.Series(lows)
    df_c = pd.Series(closes)

    # Directional movements
    up_move = df_h - df_h.shift(1)
    down_move = df_l.shift(1) - df_l
    
    # True Range
    tr1 = df_h - df_l
    tr2 = (df_h - df_c.shift(1)).abs()
    tr3 = (df_l - df_c.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    
    # Positive and Negative Directional Index
    pos_dm = up_move.where((up_move > down_move) & (up_move > 0), 0)
    neg_dm = down_move.where((down_move > up_move) & (down_move > 0), 0)
    
    # Smooth using Wilder's method
    alpha = 1.0 / period
    pos_di = 100.0 * pos_dm.ewm(alpha=alpha, adjust=False).mean() / tr.ewm(alpha=alpha, adjust=False).mean()
    neg_di = 100.0 * neg_dm.ewm(alpha=alpha, adjust=False).mean() / tr.ewm(alpha=alpha, adjust=False).mean()
    
    # ADX = EMA of DX
    dx = 100.0 * (pos_di - neg_di).abs() / (pos_di + neg_di)
    adx = dx.ewm(alpha=alpha, adjust=False).mean()
    
    val = adx.iloc[-1]
    if pd.isna(val):
        return None
    return round(float(val), 4)


# ─────────────────────────────────────────────────────────────
#  Autocorrelation — Self-correlation at lag-1
# ─────────────────────────────────────────────────────────────

def compute_autocorrelation(returns: list[float], lag: int = 1) -> float | None:
    """
    Compute autocorrelation of returns at specified lag.
    Measures how much current return correlates with past returns.
    Ranges from -1 to 1.
    """
    if len(returns) < lag + 2:
        return None

    df = pd.Series(returns)
    
    # Compute lag-N autocorrelation
    autocorr = df.autocorr(lag=lag)
    
    if pd.isna(autocorr):
        return None
    return round(float(autocorr), 4)


# ─────────────────────────────────────────────────────────────
#  Price Action Features
# ─────────────────────────────────────────────────────────────

def compute_price_action(
    closes: list[float],
    highs: list[float],
    lows: list[float],
    period: int = 20,
) -> dict[str, float | None]:
    """
    Compute price action features:
    - High-Low range over period
    - Body size (open-close range estimate)
    - Highest close, lowest close over period
    """
    if len(closes) < period:
        return {
            "hl_range": None,
            "hl_range_pct": None,
            "highest_close_period": None,
            "lowest_close_period": None,
        }

    df_h = pd.Series(highs)
    df_l = pd.Series(lows)
    df_c = pd.Series(closes)

    hl_range = df_h.rolling(window=period).max() - df_l.rolling(window=period).min()
    current_high = df_h.rolling(window=period).max().iloc[-1]
    current_low = df_l.rolling(window=period).min().iloc[-1]
    
    hl_range_val = float(hl_range.iloc[-1])
    current_close = float(df_c.iloc[-1])
    
    # High-Low range as % of current close
    hl_range_pct = (hl_range_val / current_close * 100.0) if current_close != 0 else 0.0
    
    # Position of current close in the period's range (0=low, 1=high)
    range_span = current_high - current_low
    if range_span == 0:
        close_position = 0.5
    else:
        close_position = (current_close - current_low) / range_span

    return {
        "hl_range": round(hl_range_val, 8),
        "hl_range_pct": round(hl_range_pct, 4),
        "close_position_in_range": round(close_position, 4),
        "highest_close_period": round(current_high, 8),
        "lowest_close_period": round(current_low, 8),
    }
