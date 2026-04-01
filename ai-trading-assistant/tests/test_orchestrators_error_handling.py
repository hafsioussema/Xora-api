import pytest

from app.services.orchestrators import (
    ExplanationOrchestrator,
    OrchestratorExecutionError,
    PredictionOrchestrator,
)


class _FakeCollection:
    async def find_one(self, *_args, **_kwargs):
        return None


class _FakeDB:
    def __getitem__(self, _name: str):
        return _FakeCollection()


@pytest.mark.asyncio
async def test_prediction_orchestrator_fails_closed_and_marks_retriable():
    orch = PredictionOrchestrator(_FakeDB())

    async def _predict(*_args, **_kwargs):
        raise TimeoutError("temporary upstream timeout")

    orch.ml_engine.predict = _predict

    with pytest.raises(OrchestratorExecutionError) as exc:
        await orch.predict(symbol="BTC/USDT", timeframe="1h")

    assert exc.value.retriable is True
    assert exc.value.event["error_class"] == "retriable"
    assert orch.error_metrics["retriable"] == 1


@pytest.mark.asyncio
async def test_explanation_orchestrator_returns_structured_error_event():
    orch = ExplanationOrchestrator(_FakeDB())

    async def _latest(*_args, **_kwargs):
        return {"prediction": "bullish"}

    async def _explain(*_args, **_kwargs):
        raise ValueError("invalid SHAP payload")

    orch.predictions_repo.get_latest = _latest
    orch.explanation_svc.explain_prediction = _explain

    result = await orch.explain(symbol="BTC/USDT", timeframe="1h")

    assert result["status"] == "error"
    assert result["error"]["type"] == "orchestrator_error"
    assert result["error"]["orchestrator"] == "explanation"
    assert result["error"]["error_class"] == "fatal"
    assert orch.error_metrics["fatal"] == 1
