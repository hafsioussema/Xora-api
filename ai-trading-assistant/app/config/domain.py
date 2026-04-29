from pydantic import BaseModel, Field, model_validator

class DecisionEngineConfig(BaseModel):
    """Typed decision engine heuristics and thresholds loaded from settings."""

    default_prediction_weight: float = Field(default=0.70, ge=0.0, le=1.0)
    default_risk_weight: float = Field(default=0.30, ge=0.0, le=1.0)
    default_buy_sell_confidence_threshold: float = Field(default=0.55, ge=0.0, le=1.0)
    default_wait_confidence_threshold: float = Field(default=0.50, ge=0.0, le=1.0)
    default_position_size_multiplier: float = Field(default=1.0, ge=0.0, le=3.0)
    default_per_action_multiplier: float = Field(default=1.0, ge=0.0, le=3.0)

    recalibration_stale_hours: int = Field(default=6, ge=1, le=168)
    recalibration_min_closed_samples: int = Field(default=8, ge=1, le=2000)
    recalibration_min_group_samples: int = Field(default=8, ge=1, le=2000)
    feedback_profile_lookback_days: int = Field(default=30, ge=1, le=365)
    feedback_profile_stale_hours: int = Field(default=2, ge=1, le=168)
    feedback_min_closed_samples: int = Field(default=6, ge=1, le=2000)
    feedback_calibration_penalty_coeff: float = Field(default=0.35, ge=0.0, le=2.0)
    feedback_action_win_rate_coeff: float = Field(default=0.20, ge=0.0, le=2.0)
    feedback_threshold_wr_coeff: float = Field(default=0.10, ge=0.0, le=2.0)
    feedback_threshold_calibration_coeff: float = Field(default=0.10, ge=0.0, le=2.0)
    feedback_max_confidence_delta: float = Field(default=0.15, ge=0.0, le=0.5)
    memory_rag_enabled: bool = Field(default=True)
    memory_rag_lookback_days: int = Field(default=90, ge=1, le=3650)
    memory_rag_min_samples: int = Field(default=6, ge=1, le=5000)
    memory_rag_min_win_rate_for_trade: float = Field(default=0.42, ge=0.0, le=1.0)
    memory_rag_confidence_coeff: float = Field(default=0.30, ge=0.0, le=2.0)
    memory_rag_size_coeff: float = Field(default=0.80, ge=0.0, le=3.0)
    memory_rag_max_confidence_delta: float = Field(default=0.12, ge=0.0, le=0.5)
    memory_rag_size_multiplier_min: float = Field(default=0.50, ge=0.0, le=3.0)
    memory_rag_size_multiplier_max: float = Field(default=1.50, ge=0.0, le=5.0)
    memory_rag_similarity_threshold: float = Field(default=0.25, ge=0.0, le=1.0)
    memory_rag_examples_limit: int = Field(default=5, ge=1, le=50)

    formula_base_prediction_weight: float = Field(default=0.75, ge=0.0, le=1.0)
    formula_win_rate_center: float = Field(default=0.50, ge=0.0, le=1.0)
    formula_prediction_gap_coeff: float = Field(default=0.60, ge=0.0, le=2.0)
    formula_prediction_wr_coeff: float = Field(default=0.20, ge=0.0, le=2.0)
    formula_prediction_weight_min: float = Field(default=0.55, ge=0.0, le=1.0)
    formula_prediction_weight_max: float = Field(default=0.80, ge=0.0, le=1.0)

    formula_threshold_base: float = Field(default=0.55, ge=0.0, le=1.0)
    formula_threshold_wr_coeff: float = Field(default=0.12, ge=0.0, le=2.0)
    formula_threshold_gap_coeff: float = Field(default=0.10, ge=0.0, le=2.0)
    formula_threshold_min: float = Field(default=0.45, ge=0.0, le=1.0)
    formula_threshold_max: float = Field(default=0.70, ge=0.0, le=1.0)
    formula_wait_threshold_delta: float = Field(default=0.05, ge=0.0, le=1.0)
    formula_wait_threshold_floor: float = Field(default=0.35, ge=0.0, le=1.0)

    formula_size_base: float = Field(default=0.80, ge=0.0, le=3.0)
    formula_size_wr_coeff: float = Field(default=0.40, ge=0.0, le=3.0)
    formula_size_min: float = Field(default=0.75, ge=0.0, le=3.0)
    formula_size_max: float = Field(default=1.20, ge=0.0, le=3.0)

    per_action_multiplier_min: float = Field(default=0.75, ge=0.0, le=3.0)
    per_action_multiplier_max: float = Field(default=1.25, ge=0.0, le=3.0)

    drift_confidence_shift_threshold: float = Field(default=0.08, ge=0.0, le=1.0)
    drift_win_rate_shift_threshold: float = Field(default=0.08, ge=0.0, le=1.0)
    drift_ece_shift_threshold: float = Field(default=0.06, ge=0.0, le=1.0)
    drift_min_total_days: int = Field(default=14, ge=1, le=3650)
    drift_min_split_days: int = Field(default=7, ge=1, le=3650)

    calibration_bins_min: int = Field(default=3, ge=2, le=100)
    calibration_bins_max: int = Field(default=20, ge=2, le=100)

    explainability_high_confidence_threshold: float = Field(default=0.70, ge=0.0, le=1.0)
    explainability_low_confidence_threshold: float = Field(default=0.50, ge=0.0, le=1.0)

    risk_gate_blocked_score_threshold: float = Field(default=90.0, ge=0.0, le=100.0)
    risk_gate_near_exposure_ratio: float = Field(default=0.80, ge=0.0, le=1.0)
    risk_gate_high_score_threshold: float = Field(default=70.0, ge=0.0, le=100.0)
    risk_gate_size_reduction_multiplier: float = Field(default=0.50, ge=0.0, le=1.0)
    risk_gate_low_confidence_wait_threshold: float = Field(default=0.50, ge=0.0, le=1.0)

    allowed_timeframes: list[str] = Field(default_factory=lambda: ["5m", "15m", "1h", "4h", "1d"])

    @model_validator(mode="after")
    def validate_ranges(self) -> "DecisionEngineConfig":
        if abs((self.default_prediction_weight + self.default_risk_weight) - 1.0) > 1e-6:
            raise ValueError("Decision defaults must satisfy prediction_weight + risk_weight = 1.0")
        if self.formula_prediction_weight_min > self.formula_prediction_weight_max:
            raise ValueError("formula_prediction_weight_min must be <= formula_prediction_weight_max")
        if self.formula_threshold_min > self.formula_threshold_max:
            raise ValueError("formula_threshold_min must be <= formula_threshold_max")
        if self.formula_size_min > self.formula_size_max:
            raise ValueError("formula_size_min must be <= formula_size_max")
        if self.per_action_multiplier_min > self.per_action_multiplier_max:
            raise ValueError("per_action_multiplier_min must be <= per_action_multiplier_max")
        if self.memory_rag_size_multiplier_min > self.memory_rag_size_multiplier_max:
            raise ValueError("memory_rag_size_multiplier_min must be <= memory_rag_size_multiplier_max")
        if self.calibration_bins_min > self.calibration_bins_max:
            raise ValueError("calibration_bins_min must be <= calibration_bins_max")
        if self.drift_min_split_days > self.drift_min_total_days:
            raise ValueError("drift_min_split_days must be <= drift_min_total_days")
        if self.default_wait_confidence_threshold > self.default_buy_sell_confidence_threshold:
            raise ValueError("default_wait_confidence_threshold must be <= default_buy_sell_confidence_threshold")
        if self.explainability_low_confidence_threshold > self.explainability_high_confidence_threshold:
            raise ValueError("explainability low threshold must be <= high threshold")
        if self.risk_gate_high_score_threshold > self.risk_gate_blocked_score_threshold:
            raise ValueError("risk_gate_high_score_threshold must be <= risk_gate_blocked_score_threshold")
        if not self.allowed_timeframes:
            raise ValueError("allowed_timeframes cannot be empty")
        return self


class RiskConfig(BaseModel):
    """Risk-domain settings and thresholds."""

    gate_blocked_score_threshold: float = Field(default=90.0, ge=0.0, le=100.0)
    gate_high_score_threshold: float = Field(default=70.0, ge=0.0, le=100.0)
    gate_near_exposure_ratio: float = Field(default=0.80, ge=0.0, le=1.0)
    gate_size_reduction_multiplier: float = Field(default=0.50, ge=0.0, le=1.0)
    gate_low_confidence_wait_threshold: float = Field(default=0.50, ge=0.0, le=1.0)
    outcome_auto_resolve_max_candle_age_minutes: int = Field(default=180, ge=1, le=10080)

    @model_validator(mode="after")
    def validate_ranges(self) -> "RiskConfig":
        if self.gate_high_score_threshold > self.gate_blocked_score_threshold:
            raise ValueError("gate_high_score_threshold must be <= gate_blocked_score_threshold")
        return self


class RealtimeConfig(BaseModel):
    """Realtime decision pipeline settings."""

    enabled: bool = True
    timeframe: str = Field(default="1h")
    max_users_per_symbol: int = Field(default=50, ge=1, le=1000)
    min_refresh_interval_seconds: int = Field(default=30, ge=1, le=3600)
    recalibration_event_threshold: int = Field(default=5, ge=1, le=500)
    recalibration_interval_minutes: int = Field(default=30, ge=1, le=1440)
    calibration_refresh_interval_minutes: int = Field(default=15, ge=1, le=1440)
    snapshot_days: int = Field(default=30, ge=1, le=365)

    @model_validator(mode="after")
    def validate_timeframe(self) -> "RealtimeConfig":
        if not self.timeframe or not str(self.timeframe).strip():
            raise ValueError("realtime timeframe cannot be empty")
        return self


class RagConfig(BaseModel):
    """RAG and retrieval settings."""

    chunk_size_tokens: int = Field(default=400, ge=50, le=4000)
    chunk_overlap_tokens: int = Field(default=60, ge=0, le=1000)
    retention_days: int = Field(default=30, ge=1, le=3650)
    hybrid_vector_weight: float = Field(default=0.55, ge=0.0, le=1.0)
    hybrid_keyword_weight: float = Field(default=0.30, ge=0.0, le=1.0)
    hybrid_freshness_weight: float = Field(default=0.15, ge=0.0, le=1.0)
    reranker_enabled: bool = True
    reranker_model_name: str = Field(default="cross-encoder/ms-marco-MiniLM-L-6-v2")
    reranker_pool_size: int = Field(default=24, ge=1, le=200)
    scheduler_ingestion_enabled: bool = True

    @model_validator(mode="after")
    def validate_weights(self) -> "RagConfig":
        total = self.hybrid_vector_weight + self.hybrid_keyword_weight + self.hybrid_freshness_weight
        if abs(total - 1.0) > 1e-6:
            raise ValueError("RAG hybrid weights must sum to 1.0")
        if self.chunk_overlap_tokens >= self.chunk_size_tokens:
            raise ValueError("rag_chunk_overlap_tokens must be < rag_chunk_size_tokens")
        if not self.reranker_model_name.strip():
            raise ValueError("rag_reranker_model_name cannot be empty")
        return self


class AlertsConfig(BaseModel):
    """Alerting and delivery settings."""

    delivery_retry_max_attempts: int = Field(default=3, ge=1, le=10)
    delivery_retry_backoff_seconds: float = Field(default=1.5, ge=0.0, le=60.0)
    webhook_timeout_seconds: float = Field(default=8.0, ge=1.0, le=120.0)
    email_enabled: bool = False
    email_smtp_host: str = ""
    email_smtp_port: int = Field(default=587, ge=1, le=65535)
    email_smtp_username: str = ""
    email_smtp_password: str = ""
    email_from: str = ""
    email_use_starttls: bool = True
    email_use_ssl: bool = False
    telegram_bot_token: str = ""

    @model_validator(mode="after")
    def validate_email_adapter(self) -> "AlertsConfig":
        if self.email_use_ssl and self.email_use_starttls:
            raise ValueError("email_use_ssl and email_use_starttls cannot both be enabled")
        if self.email_enabled:
            if not self.email_smtp_host.strip():
                raise ValueError("decision_alert_email_smtp_host is required when email is enabled")
            if not self.email_from.strip():
                raise ValueError("decision_alert_email_from is required when email is enabled")
        return self
