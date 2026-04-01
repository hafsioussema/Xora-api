"""
Pure deterministic risk calculations.
No external dependencies, no side effects — pure math functions
that are easy to test and explain.
"""
import math


# ─────────────────────────────────────────────────────────────
#  Position Sizing — Fixed Fractional (Kelly-inspired)
# ─────────────────────────────────────────────────────────────

def calculate_position_size(
    portfolio_value: float,
    risk_per_trade_pct: float,
    entry_price: float,
    stop_loss_price: float | None,
    max_position_pct: float = 10.0,
) -> dict:
    """
    Calculate position size using fixed-fractional risk method.

    Logic:
      risk_amount = portfolio * risk_per_trade_pct
      risk_per_unit = |entry - stop_loss|
      position_units = risk_amount / risk_per_unit
      position_value = position_units * entry

    Capped at max_position_pct of portfolio.
    """
    if entry_price <= 0:
        return _invalid_position("invalid_entry_price", "Invalid input: entry_price must be > 0")
    if portfolio_value <= 0:
        return _invalid_position("invalid_portfolio_value", "Invalid input: portfolio_value must be > 0")
    if stop_loss_price is None or not math.isfinite(stop_loss_price):
        return _invalid_position("invalid_stop_loss_price", "Invalid input: stop_loss_price must be a finite number")

    risk_fraction = risk_per_trade_pct / 100.0
    risk_amount = portfolio_value * risk_fraction

    risk_per_unit = abs(entry_price - stop_loss_price)
    if risk_per_unit == 0:
        return _empty_position("Stop loss equals entry — cannot size position")

    raw_units = risk_amount / risk_per_unit
    raw_value = raw_units * entry_price

    # Cap at max position
    max_value = portfolio_value * (max_position_pct / 100.0)
    if raw_value > max_value:
        raw_units = max_value / entry_price
        raw_value = max_value
        capped = True
    else:
        capped = False

    return {
        "position_units": round(raw_units, 4),
        "position_value": round(raw_value, 2),
        "position_pct_of_portfolio": round((raw_value / portfolio_value) * 100, 2),
        "risk_amount": round(risk_amount, 2),
        "risk_per_unit": round(risk_per_unit, 8),
        "capped_at_max": capped,
        "is_valid_input": True,
        "error_code": None,
        "explanation": (
            f"Risking {risk_per_trade_pct}% of ${portfolio_value:.0f} = "
            f"${risk_amount:.2f}. With ${risk_per_unit:.6f}/unit risk, "
            f"buy {raw_units:.2f} units (${raw_value:.2f})."
            + (" [CAPPED at max position]" if capped else "")
        ),
    }


def _empty_position(reason: str) -> dict:
    return {
        "position_units": 0, "position_value": 0,
        "position_pct_of_portfolio": 0, "risk_amount": 0,
        "risk_per_unit": 0, "capped_at_max": False,
        "is_valid_input": True,
        "error_code": None,
        "explanation": f"No position: {reason}",
    }


def _invalid_position(error_code: str, reason: str) -> dict:
    return {
        "position_units": 0,
        "position_value": 0,
        "position_pct_of_portfolio": 0,
        "risk_amount": 0,
        "risk_per_unit": 0,
        "capped_at_max": False,
        "is_valid_input": False,
        "error_code": error_code,
        "explanation": f"No position: {reason}",
    }


# ─────────────────────────────────────────────────────────────
#  Stop Loss — Volatility-Based (ATR-style)
# ─────────────────────────────────────────────────────────────

def calculate_stop_loss(
    entry_price: float,
    volatility: float,
    prediction: str,
    confidence: float,
    atr: float | None = None,
    atr_multiplier: float = 2.0,
    min_stop_pct: float = 1.0,
    max_stop_pct: float = 8.0,
) -> dict:
    """
    Calculate dynamic stop loss based on ATR or volatility and prediction confidence.

    Logic:
      base_distance = atr * atr_multiplier 
      (Fallback: volatility * atr_multiplier * entry_price)
      Adjust by confidence: higher confidence → tighter stop
      For bearish predictions: use tighter stops
    """
    if entry_price <= 0:
        return {
            "stop_loss_price": None,
            "stop_loss_pct": None,
            "take_profit_price": None,
            "take_profit_pct": None,
            "risk_reward_ratio": None,
            "is_valid_input": False,
            "error_code": "invalid_entry_price",
            "explanation": "Invalid input: entry_price must be > 0. Stop-loss and take-profit were not computed.",
        }

    # Base stop distance as % of price
    if atr is not None and atr > 0:
        base_pct = (atr * atr_multiplier / entry_price) * 100
    else:
        # Fallback to volatility if ATR not provided
        base_pct = volatility * atr_multiplier * 100 if volatility > 0 else (min_stop_pct + max_stop_pct) / 2

    # Confidence adjustment: higher confidence → slightly tighter stop
    confidence_factor = 1.0 - (confidence - 0.5) * 0.3  # 0.85–1.15 range
    adjusted_pct = base_pct * max(confidence_factor, 0.5)

    # Prediction adjustment
    if prediction == "bearish":
        adjusted_pct *= 0.75  # tighter stop for bearish
    elif prediction == "bullish":
        adjusted_pct *= 1.1   # wider stop for bullish (more room)

    # Clamp
    stop_pct = max(min_stop_pct, min(adjusted_pct, max_stop_pct))
    stop_price = entry_price * (1 - stop_pct / 100)

    # Take profit at 2:1 reward/risk minimum
    rr_ratio = 2.5 if prediction == "bullish" else 1.5
    tp_pct = stop_pct * rr_ratio
    tp_price = entry_price * (1 + tp_pct / 100)

    return {
        "stop_loss_price": round(stop_price, 8),
        "stop_loss_pct": round(stop_pct, 2),
        "take_profit_price": round(tp_price, 8),
        "take_profit_pct": round(tp_pct, 2),
        "risk_reward_ratio": round(rr_ratio, 2),
        "is_valid_input": True,
        "error_code": None,
        "explanation": (
            f"Volatility={volatility:.4f}, multiplier={atr_multiplier}x → "
            f"base stop={base_pct:.2f}%. Adjusted for {prediction} prediction "
            f"(confidence={confidence:.0%}) → stop={stop_pct:.2f}%, "
            f"TP={tp_pct:.2f}% (RR {rr_ratio}:1)."
        ),
    }


# ─────────────────────────────────────────────────────────────
#  Portfolio Allocation — Risk-Parity Inspired
# ─────────────────────────────────────────────────────────────

def calculate_allocation(
    prediction: str,
    confidence: float,
    volatility: float,
    sentiment_score: float = 0.0,
    current_exposure_pct: float = 0.0,
    max_exposure_pct: float = 25.0,
) -> dict:
    """
    Suggest portfolio allocation based on prediction, confidence,
    volatility, and sentiment.

    Logic:
      base_allocation = confidence-weighted max exposure
      Reduce for high volatility (inverse relationship)
      Adjust for sentiment alignment
      For bearish: suggest reducing exposure
    """
    if prediction == "bearish":
        # Reduce or exit position
        target_pct = max(0.0, current_exposure_pct * (1 - confidence))
        action = "reduce"
        explanation = (
            f"Bearish prediction (confidence={confidence:.0%}). "
            f"Reducing exposure from {current_exposure_pct:.1f}% to {target_pct:.1f}%."
        )
    elif prediction == "bullish":
        # Scale in based on confidence and volatility
        vol_factor = max(0.3, 1.0 - volatility * 5)  # high vol → less allocation
        sentiment_bonus = max(0.0, sentiment_score * 0.1)  # positive sentiment → slight boost
        raw_pct = max_exposure_pct * confidence * vol_factor + sentiment_bonus * 100
        target_pct = min(raw_pct, max_exposure_pct)
        action = "increase" if target_pct > current_exposure_pct else "hold"
        explanation = (
            f"Bullish prediction (confidence={confidence:.0%}). "
            f"Vol factor={vol_factor:.2f}, sentiment bonus={sentiment_bonus:.2f}. "
            f"Target allocation={target_pct:.1f}% (max={max_exposure_pct}%)."
        )
    else:
        # Neutral: hold current or slight reduction
        target_pct = current_exposure_pct * 0.9  # slight de-risk
        action = "hold"
        explanation = (
            f"Neutral prediction. Holding near current exposure "
            f"({current_exposure_pct:.1f}% → {target_pct:.1f}%)."
        )

    change_pct = round(target_pct - current_exposure_pct, 2)

    return {
        "action": action,
        "current_exposure_pct": round(current_exposure_pct, 2),
        "target_exposure_pct": round(target_pct, 2),
        "change_pct": change_pct,
        "max_exposure_pct": max_exposure_pct,
        "explanation": explanation,
    }


# ─────────────────────────────────────────────────────────────
#  Drawdown Monitoring
# ─────────────────────────────────────────────────────────────

def calculate_drawdown(
    peak_value: float,
    current_value: float,
    max_drawdown_threshold_pct: float = 10.0,
) -> dict:
    """
    Calculate current drawdown from peak.

    drawdown_pct = (peak - current) / peak * 100
    """
    if peak_value <= 0:
        return {
            "drawdown_pct": 0.0,
            "drawdown_amount": 0.0,
            "status": "unknown",
            "breach": False,
            "explanation": "No peak value available.",
        }

    drawdown_amount = peak_value - current_value
    drawdown_pct = (drawdown_amount / peak_value) * 100 if peak_value > 0 else 0.0

    # Classify severity
    if drawdown_pct <= 2:
        status = "normal"
    elif drawdown_pct <= 5:
        status = "caution"
    elif drawdown_pct <= max_drawdown_threshold_pct:
        status = "warning"
    else:
        status = "critical"

    breach = drawdown_pct > max_drawdown_threshold_pct

    return {
        "drawdown_pct": round(drawdown_pct, 2),
        "drawdown_amount": round(drawdown_amount, 2),
        "peak_value": round(peak_value, 2),
        "current_value": round(current_value, 2),
        "status": status,
        "breach": breach,
        "threshold_pct": max_drawdown_threshold_pct,
        "explanation": (
            f"Portfolio at ${current_value:.2f} vs peak ${peak_value:.2f} "
            f"→ drawdown={drawdown_pct:.2f}% (threshold={max_drawdown_threshold_pct}%). "
            f"Status: {status.upper()}"
            + (". ⚠️ THRESHOLD BREACHED!" if breach else ".")
        ),
    }


# ─────────────────────────────────────────────────────────────
#  Risk Score — Composite
# ─────────────────────────────────────────────────────────────

def calculate_risk_score(
    volatility: float,
    drawdown_pct: float,
    confidence: float,
    prediction: str,
) -> dict:
    """
    Compute a composite risk score (0–100, higher = more risky).

    Components:
      - Volatility component (0–40): scaled by vol level
      - Drawdown component (0–30): scaled by dd severity
      - Prediction component (0–30): bearish → high risk
    """
    # Volatility: 0–40 points
    vol_score = min(40, volatility * 400)

    # Drawdown: 0–30 points
    dd_score = min(30, drawdown_pct * 3)

    # Prediction: 0–30 points
    if prediction == "bearish":
        pred_score = 30 * confidence
    elif prediction == "neutral":
        pred_score = 15
    else:  # bullish
        pred_score = 30 * (1 - confidence)

    total = vol_score + dd_score + pred_score
    total = max(0, min(100, total))

    # Classify
    if total <= 25:
        level = "low"
    elif total <= 50:
        level = "moderate"
    elif total <= 75:
        level = "high"
    else:
        level = "extreme"

    return {
        "risk_score": round(total, 1),
        "risk_level": level,
        "components": {
            "volatility": round(vol_score, 1),
            "drawdown": round(dd_score, 1),
            "prediction": round(pred_score, 1),
        },
        "explanation": (
            f"Risk score {total:.0f}/100 ({level}): "
            f"vol={vol_score:.0f}/40, dd={dd_score:.0f}/30, pred={pred_score:.0f}/30."
        ),
    }
