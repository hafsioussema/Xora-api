import pytest
from pydantic import ValidationError

from app.config import DecisionEngineConfig


def test_decision_config_rejects_invalid_weight_sum():
    with pytest.raises(ValidationError):
        DecisionEngineConfig(
            default_prediction_weight=0.8,
            default_risk_weight=0.3,
        )


def test_decision_config_rejects_invalid_threshold_ranges():
    with pytest.raises(ValidationError):
        DecisionEngineConfig(
            formula_threshold_min=0.8,
            formula_threshold_max=0.7,
        )
