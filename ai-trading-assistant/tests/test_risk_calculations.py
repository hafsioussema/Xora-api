from app.services.risk_calculations import calculate_position_size, calculate_stop_loss


def test_calculate_stop_loss_returns_invalid_input_for_non_positive_entry_price():
    result = calculate_stop_loss(
        entry_price=0.0,
        volatility=0.03,
        prediction="bullish",
        confidence=0.75,
    )

    assert result["is_valid_input"] is False
    assert result["error_code"] == "invalid_entry_price"
    assert result["stop_loss_price"] is None
    assert result["take_profit_price"] is None


def test_position_size_blocks_when_stop_loss_price_invalid():
    sl = calculate_stop_loss(
        entry_price=0.0,
        volatility=0.02,
        prediction="neutral",
        confidence=0.5,
    )

    sizing = calculate_position_size(
        portfolio_value=10_000.0,
        risk_per_trade_pct=2.0,
        entry_price=100.0,
        stop_loss_price=sl["stop_loss_price"],
        max_position_pct=25.0,
    )

    assert sizing["is_valid_input"] is False
    assert sizing["error_code"] == "invalid_stop_loss_price"
    assert sizing["position_units"] == 0
    assert sizing["position_value"] == 0
