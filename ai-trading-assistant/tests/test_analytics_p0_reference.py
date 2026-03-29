"""Tests for fixed Analytics P0 reference dataset consistency."""

from app.services.analytics_p0_reference import build_p0_reference_dataset


def test_p0_reference_dataset_has_required_kpis_and_curve():
    payload = build_p0_reference_dataset()

    assert payload["dataset_id"] == "analytics_p0_reference_v1"
    assert payload["schema_version"] == "1.0"
    assert payload["fixed_dataset"] is True

    kpis = payload["kpis"]
    assert set(kpis.keys()) == {
        "win_rate",
        "max_drawdown_pct",
        "expectancy",
        "profit_factor",
    }
    assert 0.0 <= float(kpis["win_rate"]) <= 1.0
    assert float(kpis["profit_factor"]) > 0.0

    curve = payload["equity_curve"]
    assert isinstance(curve, list) and len(curve) >= 5
    assert {"timestamp", "equity", "drawdown_pct"}.issubset(curve[0].keys())


def test_p0_reference_validation_signature_is_deterministic():
    payload_a = build_p0_reference_dataset()
    payload_b = build_p0_reference_dataset()

    assert payload_a["validation_signature"] == payload_b["validation_signature"]
    assert "wr=" in payload_a["validation_signature"]
    assert "points=" in payload_a["validation_signature"]
