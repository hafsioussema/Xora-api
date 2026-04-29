"""
Explanation Layer Service
Generates SHAP-based feature importance, rule-based factor analysis,
and optional LLM narrative for ML predictions.
"""
import structlog
from datetime import datetime, timezone

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.repositories.predictions_repo import PredictionsRepository
from app.repositories.features_repo import FeaturesRepository
from app.repositories.model_versions_repo import ModelVersionsRepository
from app.repositories.explanations_repo import ExplanationsRepository
from app.services.shap_explainer import compute_shap_importance
from app.services.llm_summarizer import generate_llm_summary
from app.services.ml.inference import load_model

logger = structlog.get_logger(__name__)


class ExplanationService:
    """Orchestrates SHAP + rule-based + LLM explanations for predictions."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.predictions_repo = PredictionsRepository(db)
        self.features_repo = FeaturesRepository(db)
        self.model_versions_repo = ModelVersionsRepository(db)
        self.explanations_repo = ExplanationsRepository(db)
        self.db = db

    # ── Main Explanation Generator ───────────────────────────

    async def explain_prediction(
        self,
        symbol: str = "HBAR/USDT",
        timeframe: str = "1h",
        use_shap: bool = True,
        use_llm: bool = False,
        top_k: int = 10,
    ) -> dict:
        """
        Generate a full explanation for the latest prediction:
        1. Fetch prediction + features
        2. Compute SHAP importance (if model available)
        3. Extract rule-based factors
        4. Build narrative
        5. Optional: LLM summary
        6. Store in MongoDB
        """
        # Fetch prediction
        prediction = await self.predictions_repo.get_latest(symbol, timeframe)
        if not prediction:
            return {
                "symbol": symbol,
                "timeframe": timeframe,
                "explanation": "No prediction available for this symbol.",
                "factors": [],
                "feature_importances": [],
            }

        # Fetch features
        features_doc = await self.features_repo.get_latest(symbol, timeframe)
        features = features_doc.get("features", {}) if features_doc else {}

        pred_label = prediction.get("prediction", "neutral")
        confidence = prediction.get("confidence", 0.0)
        model_type = prediction.get("model_type", "ensemble")

        # ── SHAP importance ──────────────────────────────────
        feature_importances = []
        if use_shap and features:
            feature_importances = await self._compute_shap(
                symbol, timeframe, model_type, features, pred_label, top_k,
            )

        # ── Rule-based factors ───────────────────────────────
        factors = self._extract_factors(features)

        # Separate bullish/bearish factors
        top_bullish = [
            f["feature_name"] for f in feature_importances
            if f["direction"] == "positive"
        ][:5]
        top_bearish = [
            f["feature_name"] for f in feature_importances
            if f["direction"] == "negative"
        ][:5]

        # ── Narrative ────────────────────────────────────────
        narrative = self._build_narrative(pred_label, confidence, factors, feature_importances)

        # ── Optional LLM summary ─────────────────────────────
        llm_summary = None
        if use_llm:
            llm_summary = await generate_llm_summary(
                pred_label, confidence, feature_importances, factors, symbol,
            )

        # ── Build prediction_id ──────────────────────────────
        pred_ts = prediction.get("timestamp", datetime.now(timezone.utc))
        prediction_id = f"{symbol.replace('/', '_')}_{timeframe}_{pred_ts.isoformat() if hasattr(pred_ts, 'isoformat') else pred_ts}"

        # ── Store explanation ────────────────────────────────
        explanation_doc = {
            "prediction_id": prediction_id,
            "symbol": symbol,
            "timeframe": timeframe,
            "timestamp": datetime.now(timezone.utc),
            "prediction": pred_label,
            "confidence": confidence,
            "model_type": model_type,
            "feature_importances": feature_importances,
            "top_bullish_factors": top_bullish,
            "top_bearish_factors": top_bearish,
            "factors": factors,
            "narrative": narrative,
            "llm_summary": llm_summary,
            "created_at": datetime.now(timezone.utc),
        }
        await self.explanations_repo.save_explanation(explanation_doc)

        return explanation_doc

    # ── SHAP Computation ─────────────────────────────────────

    async def _compute_shap(
        self,
        symbol: str,
        timeframe: str,
        model_type: str,
        features: dict,
        prediction_label: str,
        top_k: int,
    ) -> list[dict]:
        """Load model and compute SHAP values."""
        try:
            # Find active model — prefer specific type, fallback to any
            types_to_try = [model_type] if model_type != "ensemble" else ["xgboost", "lightgbm"]

            for mt in types_to_try:
                version = await self.model_versions_repo.get_active_version(
                    mt, symbol, timeframe,
                )
                if version:
                    model = await load_model(self.db, version.get("gridfs_id"), version["version_id"], model_path=version.get("model_path", ""))
                    feature_names = version.get("feature_names", [])
                    return compute_shap_importance(
                        model, features, feature_names, top_k, prediction_label,
                    )

            logger.info("No active model found for SHAP — skipping")
            return []

        except Exception as exc:
            logger.warning("SHAP computation failed: %s", exc)
            return []

    # ── Rule-Based Factors ───────────────────────────────────

    @staticmethod
    def _extract_factors(features: dict) -> list[dict]:
        """Extract key indicator interpretations from features."""
        if not features:
            return []

        factor_list = []
        _rules = [
            ("rsi_14", "RSI (14)", lambda v: "overbought" if v > 70 else "oversold" if v < 30 else "neutral"),
            ("macd_histogram", "MACD Histogram", lambda v: "bullish" if v > 0 else "bearish"),
            ("macd_signal", "MACD Signal", lambda v: "bullish" if v > 0 else "bearish"),
            ("sentiment_score", "Sentiment", lambda v: "bullish" if v > 0.3 else "bearish" if v < -0.3 else "neutral"),
            ("volatility_20", "Volatility", lambda v: "high" if v > 0.05 else "low" if v < 0.02 else "moderate"),
            ("bb_upper", "Bollinger Upper", lambda v: f"{v:.6f}"),
            ("bb_lower", "Bollinger Lower", lambda v: f"{v:.6f}"),
            ("volume_change", "Volume Change", lambda v: "surging" if v > 50 else "declining" if v < -30 else "stable"),
        ]

        for key, name, interpret_fn in _rules:
            if key in features and features[key] is not None:
                val = features[key]
                factor_list.append({
                    "name": name,
                    "value": float(round(float(val), 4)),
                    "interpretation": interpret_fn(val),
                })

        return factor_list

    # ── Narrative Builder ────────────────────────────────────

    @staticmethod
    def _build_narrative(
        prediction: str,
        confidence: float,
        factors: list[dict],
        importances: list[dict],
    ) -> str:
        """Build human-readable narrative from structured data."""
        parts = [
            f"The model predicts a **{prediction}** signal with "
            f"**{confidence:.0%}** confidence."
        ]

        if importances:
            top_3 = importances[:3]
            drivers = ", ".join(
                f"{f['feature_name']} ({f['direction']})"
                for f in top_3
            )
            parts.append(f"Top drivers: {drivers}.")

        for f in factors[:4]:
            parts.append(f"• {f['name']}: {f['value']} — {f['interpretation']}")

        return "\n".join(parts)

    # ── Queries ───────────────────────────────────────────────

    async def get_explanation(
        self, symbol: str, timeframe: str = "1h"
    ) -> dict | None:
        return await self.explanations_repo.get_latest(symbol, timeframe)

    async def get_explanation_by_prediction(
        self, prediction_id: str
    ) -> dict | None:
        return await self.explanations_repo.get_by_prediction(prediction_id)

    async def get_explanation_history(
        self, symbol: str, timeframe: str = "1h", limit: int = 20
    ) -> list[dict]:
        return await self.explanations_repo.get_history(symbol, timeframe, limit)

    async def get_feature_frequency(
        self, symbol: str, limit: int = 10
    ) -> list[dict]:
        return await self.explanations_repo.get_feature_frequency(symbol, limit)
