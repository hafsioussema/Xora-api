"""
Application configuration using Pydantic Settings.
All values are loaded from environment variables / .env file.
"""
from pydantic_settings import BaseSettings
from pydantic import BaseModel, Field, model_validator
from pathlib import Path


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


class Settings(BaseSettings):
    """Global application settings."""

    # ── MongoDB ──────────────────────────────────────────────
    mongo_uri: str = Field(
        default="mongodb://localhost:27017",
        validation_alias="mongodb_uri",
        description="MongoDB connection URI",
    )
    mongo_db_name: str = Field(
        default="ai_trading_assistant",
        description="MongoDB database name",
    )
    mongo_max_pool_size: int = Field(
        default=50,
        description="MongoDB maxPoolSize for production load",
    )
    mongo_min_pool_size: int = Field(
        default=10,
        description="MongoDB minPoolSize warm connections",
    )
    mongo_max_idle_time_ms: int = Field(
        default=30000,
        description="MongoDB maxIdleTimeMS for pooled connections",
    )

    # ── Redis (optional) ─────────────────────────────────────
    redis_url: str = Field(
        default="redis://localhost:6379/0",
        description="Redis connection URL",
    )

    # ── Environment ─────────────────────────────────────────
    environment: str = Field(
        default="development",
        description="Deployment environment (production, development, local)",
    )

    # ── API ──────────────────────────────────────────────────
    api_host: str = Field(default="0.0.0.0")
    api_port: int = Field(default=8000)
    api_debug: bool = Field(default=False)
    cors_allowed_origins: str = Field(
        default="http://localhost:3000,http://127.0.0.1:3000",
        description="Comma-separated list of allowed CORS origins",
    )

    # ── Hedera ───────────────────────────────────────────────
    hedera_mirror_node_url: str = Field(
        default="https://mainnet-public.mirrornode.hedera.com",
        description="Hedera Mirror Node base URL",
    )

    # ── External Data Sources ────────────────────────────────
    binance_api_key: str = Field(default="")
    binance_api_secret: str = Field(default="")
    twitter_bearer_token: str = Field(default="")
    cryptopanic_api_key: str = Field(default="")

    # ── ML Models ────────────────────────────────────────────
    models_dir: str = Field(
        default="models",
        description="Directory to store trained ML model files",
    )

    # ── LLM (optional) ───────────────────────────────────────
    trading_assistant_name: str = Field(
        default="AI Trading Assistant",
        description="Display name used in deterministic chat responses",
    )
    trading_supported_symbols: str = Field(
        default="HBAR/USDT,BTC/USDT,ETH/USDT,SOL/USDT,BNB/USDT,ADA/USDT,XRP/USDT,DOGE/USDT",
        description="Comma-separated list of supported symbols for tool calling",
    )
    claude_api_key: str = Field(
        default="",
        description="Anthropic API key for optional LLM explanations",
    )
    ollama_base_url: str = Field(
        default="http://localhost:11434",
        description="Ollama API base URL (local or remote)",
    )
    ollama_model: str = Field(
        default="qwen2.5:3b",
        description="Ollama model to use (e.g., qwen2.5:3b, llama3.2:latest, mistral, gemma2)",
    )
    ollama_enabled: bool = Field(
        default=True,
        description="Enable Ollama for chat agent (fallback to local if disabled/fails)",
    )
    embedding_model_name: str = Field(
        default="all-MiniLM-L6-v2",
        description="Sentence-transformers model used for RAG embeddings",
    )
    rag_chunk_size_tokens: int = Field(
        default=400,
        description="Approximate chunk size (token-like words) for RAG ingestion",
    )
    rag_chunk_overlap_tokens: int = Field(
        default=60,
        description="Chunk overlap (token-like words) for RAG ingestion",
    )
    rag_retention_days: int = Field(
        default=30,
        description="Expiry horizon for RAG vector documents in days",
    )
    rag_hybrid_vector_weight: float = Field(
        default=0.55,
        description="Hybrid retrieval weight for vector similarity score",
    )
    rag_hybrid_keyword_weight: float = Field(
        default=0.30,
        description="Hybrid retrieval weight for keyword/text score",
    )
    rag_hybrid_freshness_weight: float = Field(
        default=0.15,
        description="Hybrid retrieval weight for freshness score",
    )
    rag_reranker_enabled: bool = Field(
        default=True,
        description="Enable cross-encoder reranking on hybrid retrieval candidates",
    )
    rag_reranker_model_name: str = Field(
        default="cross-encoder/ms-marco-MiniLM-L-6-v2",
        description="Cross-encoder model used for reranking retrieved chunks",
    )
    rag_reranker_pool_size: int = Field(
        default=24,
        description="Max number of hybrid candidates passed to reranker",
    )
    scheduler_rag_ingestion_enabled: bool = Field(
        default=True,
        description="Enable RAG ingestion during periodic scheduler runs",
    )

    # ── Pinecone Vector Store (P3 Migration) ──────────────────
    rag_pinecone_api_key: str = Field(
        default="",
        description="Pinecone API key for authentication",
    )
    rag_pinecone_index_name: str = Field(
        default="trading-assistant",
        description="Pinecone index name for vector storage",
    )
    rag_pinecone_namespace: str = Field(
        default="",
        description="Pinecone namespace (optional, for multi-tenancy)",
    )
    rag_pinecone_retrieval_enabled: bool = Field(
        default=True,
        description="Enable Pinecone as retrieval backend (false=Chroma only)",
    )
    rag_pinecone_primary_ratio: int = Field(
        default=100,
        description="Percentage of queries routed to Pinecone (0-100) for canary rollout",
    )
    rag_pinecone_shadow_read_enabled: bool = Field(
        default=True,
        description="Enable shadow-read metrics collection (Pinecone reads alongside Chroma)",
    )
    rag_pinecone_shadow_read_ratio: int = Field(
        default=100,
        description="Percentage of queries shadow-read from Pinecone (0-100) when enabled",
    )

    # Authentication / Authorization
    auth_enabled: bool = Field(
        default=True,
        description="Require authenticated user context on protected endpoints",
    )
    auth_validate_url: str = Field(
        default="http://localhost:3001/api/users/me",
        description="NestJS endpoint used to validate access tokens and resolve authenticated user",
    )
    auth_cache_ttl_seconds: int = Field(
        default=300,
        description="Token validation cache TTL (Redis)",
    )

    # ── OpenTelemetry (Distributed Tracing) ──────────────────
    otel_jaeger_enabled: bool = Field(
        default=False,
        description="Enable Jaeger exporter for distributed tracing",
    )
    otel_jaeger_agent_host: str = Field(
        default="localhost",
        description="Jaeger agent hostname",
    )
    otel_jaeger_agent_port: int = Field(
        default=6831,
        description="Jaeger agent port (UDP)",
    )

    # ── Scheduler ────────────────────────────────────────────
    scheduler_enabled: bool = Field(default=True)
    data_collection_interval_minutes: int = Field(default=15)
    weekly_report_scheduler_enabled: bool = Field(default=True)
    weekly_report_scheduler_day_of_week: str = Field(
        default="sun",
        description="APScheduler day_of_week value for weekly analytics report job",
    )
    weekly_report_scheduler_hour_utc: int = Field(default=23)
    weekly_report_scheduler_minute_utc: int = Field(default=0)
    weekly_report_lookback_days: int = Field(default=7)

    # ── ML Training & Monitoring ─────────────────────────────
    training_random_state: int | None = Field(
        default=None,
        description="Optional random seed for train/test split and model training",
    )
    training_cv_folds: int = Field(
        default=3,
        description="Number of walk-forward validation folds",
    )
    training_cv_purge_gap: int = Field(
        default=1,
        description="Gap (in samples) between train and test windows for purged walk-forward CV",
    )
    drift_zscore_threshold: float = Field(
        default=3.0,
        description="Absolute z-score threshold used for basic feature drift alerts",
    )

    # ── Decision Engine Heuristics ──────────────────────────
    decision_engine_default_prediction_weight: float = Field(default=0.70, ge=0.0, le=1.0)
    decision_engine_default_risk_weight: float = Field(default=0.30, ge=0.0, le=1.0)
    decision_engine_default_buy_sell_confidence_threshold: float = Field(default=0.55, ge=0.0, le=1.0)
    decision_engine_default_wait_confidence_threshold: float = Field(default=0.50, ge=0.0, le=1.0)
    decision_engine_default_position_size_multiplier: float = Field(default=1.0, ge=0.0, le=3.0)
    decision_engine_default_per_action_multiplier: float = Field(default=1.0, ge=0.0, le=3.0)

    decision_engine_recalibration_stale_hours: int = Field(default=6, ge=1, le=168)
    decision_engine_recalibration_min_closed_samples: int = Field(default=8, ge=1, le=2000)
    decision_engine_recalibration_min_group_samples: int = Field(default=8, ge=1, le=2000)

    decision_engine_formula_base_prediction_weight: float = Field(default=0.75, ge=0.0, le=1.0)
    decision_engine_formula_win_rate_center: float = Field(default=0.50, ge=0.0, le=1.0)
    decision_engine_formula_prediction_gap_coeff: float = Field(default=0.60, ge=0.0, le=2.0)
    decision_engine_formula_prediction_wr_coeff: float = Field(default=0.20, ge=0.0, le=2.0)
    decision_engine_formula_prediction_weight_min: float = Field(default=0.55, ge=0.0, le=1.0)
    decision_engine_formula_prediction_weight_max: float = Field(default=0.80, ge=0.0, le=1.0)

    decision_engine_formula_threshold_base: float = Field(default=0.55, ge=0.0, le=1.0)
    decision_engine_formula_threshold_wr_coeff: float = Field(default=0.12, ge=0.0, le=2.0)
    decision_engine_formula_threshold_gap_coeff: float = Field(default=0.10, ge=0.0, le=2.0)
    decision_engine_formula_threshold_min: float = Field(default=0.45, ge=0.0, le=1.0)
    decision_engine_formula_threshold_max: float = Field(default=0.70, ge=0.0, le=1.0)
    decision_engine_formula_wait_threshold_delta: float = Field(default=0.05, ge=0.0, le=1.0)
    decision_engine_formula_wait_threshold_floor: float = Field(default=0.35, ge=0.0, le=1.0)

    decision_engine_formula_size_base: float = Field(default=0.80, ge=0.0, le=3.0)
    decision_engine_formula_size_wr_coeff: float = Field(default=0.40, ge=0.0, le=3.0)
    decision_engine_formula_size_min: float = Field(default=0.75, ge=0.0, le=3.0)
    decision_engine_formula_size_max: float = Field(default=1.20, ge=0.0, le=3.0)

    decision_engine_per_action_multiplier_min: float = Field(default=0.75, ge=0.0, le=3.0)
    decision_engine_per_action_multiplier_max: float = Field(default=1.25, ge=0.0, le=3.0)

    decision_engine_drift_confidence_shift_threshold: float = Field(default=0.08, ge=0.0, le=1.0)
    decision_engine_drift_win_rate_shift_threshold: float = Field(default=0.08, ge=0.0, le=1.0)
    decision_engine_drift_ece_shift_threshold: float = Field(default=0.06, ge=0.0, le=1.0)
    decision_engine_drift_min_total_days: int = Field(default=14, ge=1, le=3650)
    decision_engine_drift_min_split_days: int = Field(default=7, ge=1, le=3650)

    decision_engine_calibration_bins_min: int = Field(default=3, ge=2, le=100)
    decision_engine_calibration_bins_max: int = Field(default=20, ge=2, le=100)

    decision_engine_explainability_high_confidence_threshold: float = Field(default=0.70, ge=0.0, le=1.0)
    decision_engine_explainability_low_confidence_threshold: float = Field(default=0.50, ge=0.0, le=1.0)

    decision_engine_risk_gate_blocked_score_threshold: float = Field(default=90.0, ge=0.0, le=100.0)
    decision_engine_risk_gate_near_exposure_ratio: float = Field(default=0.80, ge=0.0, le=1.0)
    decision_engine_risk_gate_high_score_threshold: float = Field(default=70.0, ge=0.0, le=100.0)
    decision_engine_risk_gate_size_reduction_multiplier: float = Field(default=0.50, ge=0.0, le=1.0)
    decision_engine_risk_gate_low_confidence_wait_threshold: float = Field(default=0.50, ge=0.0, le=1.0)

    decision_engine_allowed_timeframes: str = Field(
        default="5m,15m,1h,4h,1d",
        description="Comma-separated list of allowed decision engine timeframes",
    )

    # ── Decision Engine Production Hardening ────────────────
    decision_recommend_rate_limit_requests: int = Field(
        default=20,
        ge=1,
        le=10000,
        description="Max recommend calls per user per sliding window",
    )
    decision_recommend_rate_limit_window_seconds: int = Field(
        default=60,
        ge=1,
        le=86400,
        description="Sliding window size for recommend rate limiting",
    )
    decision_recommend_use_server_portfolio_context: bool = Field(
        default=True,
        description="Override client-provided portfolio context with server sandbox state when available",
    )
    decision_history_ttl_days: int = Field(
        default=180,
        ge=0,
        le=3650,
        description="TTL retention for decision_history in days (0 disables TTL index)",
    )

    # ── Decision Engine Automation (Phase 3) ────────────────
    decision_outcome_scheduler_enabled: bool = Field(
        default=True,
        description="Enable background auto-resolution of pending decision outcomes",
    )
    decision_outcome_scheduler_interval_minutes: int = Field(
        default=5,
        ge=1,
        le=1440,
        description="Scheduler interval for auto outcome resolution and alert dispatch",
    )
    decision_outcome_auto_resolve_lookback_hours: int = Field(
        default=72,
        ge=1,
        le=720,
        description="Lookback window for pending decisions auto-resolution",
    )
    decision_outcome_auto_resolve_limit: int = Field(
        default=300,
        ge=1,
        le=5000,
        description="Max pending decisions processed per user per auto-resolution run",
    )
    decision_outcome_auto_resolve_max_candle_age_minutes: int = Field(
        default=180,
        ge=1,
        le=10080,
        description="Skip auto-resolution when latest candle is older than this many minutes",
    )

    decision_alert_delivery_retry_max_attempts: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Max retry attempts for channel delivery failures",
    )
    decision_alert_delivery_retry_backoff_seconds: float = Field(
        default=1.5,
        ge=0.0,
        le=60.0,
        description="Linear backoff seconds between delivery retries",
    )
    decision_alert_webhook_timeout_seconds: float = Field(
        default=8.0,
        ge=1.0,
        le=120.0,
        description="Webhook delivery request timeout",
    )

    decision_alert_email_enabled: bool = Field(
        default=False,
        description="Enable SMTP email delivery adapter for decision alerts",
    )
    decision_alert_email_smtp_host: str = Field(default="")
    decision_alert_email_smtp_port: int = Field(default=587, ge=1, le=65535)
    decision_alert_email_smtp_username: str = Field(default="")
    decision_alert_email_smtp_password: str = Field(default="")
    decision_alert_email_from: str = Field(default="")
    decision_alert_email_use_starttls: bool = Field(default=True)
    decision_alert_email_use_ssl: bool = Field(default=False)

    # ── Decision Event Bus ───────────────────────────────────
    decision_event_bus_use_redis: bool = Field(
        default=True,
        description="Enable Redis-backed fanout for decision realtime events across instances",
    )
    decision_event_bus_channel: str = Field(
        default="decision_events",
        description="Redis pub/sub channel for decision realtime events",
    )

    # ── Prediction Orchestrator Tuning ───────────────────────
    decision_prediction_cross_check_confidence_threshold: float = Field(default=0.60, ge=0.0, le=1.0)
    decision_prediction_indicator_override_min_confidence: float = Field(default=0.58, ge=0.0, le=1.0)
    decision_prediction_conflict_resolution_delta: float = Field(default=0.20, ge=0.0, le=1.0)
    decision_prediction_ml_blend_weight: float = Field(default=0.60, ge=0.0, le=1.0)
    decision_prediction_indicator_blend_weight: float = Field(default=0.40, ge=0.0, le=1.0)

    # ── Multi-Asset Correlation Overlay ─────────────────────
    decision_correlation_reference_assets: str = Field(
        default="BTC/USDT,ETH/USDT,SOL/USDT",
        description="Comma-separated reference assets used for correlation-aware sizing",
    )
    decision_correlation_lookback_candles: int = Field(
        default=120,
        ge=20,
        le=5000,
        description="Number of candles used to estimate rolling pairwise correlations",
    )
    decision_correlation_high_threshold: float = Field(default=0.75, ge=0.0, le=1.0)
    decision_correlation_penalty_coeff: float = Field(default=0.25, ge=0.0, le=1.0)
    decision_correlation_penalty_floor: float = Field(default=0.70, ge=0.0, le=1.0)

    # ── Decision Engine Real-Time Intelligence (Phase 4) ───
    decision_realtime_enabled: bool = Field(
        default=True,
        description="Enable event-driven decision intelligence loop",
    )
    decision_realtime_timeframe: str = Field(
        default="1h",
        description="Primary timeframe for candle-close decision refresh triggers",
    )
    decision_realtime_max_users_per_symbol: int = Field(
        default=50,
        ge=1,
        le=1000,
        description="Max users processed per symbol trigger in real-time decision refresh",
    )
    decision_realtime_min_refresh_interval_seconds: int = Field(
        default=30,
        ge=1,
        le=3600,
        description="Minimum interval between event-driven decision refreshes per user/symbol/timeframe",
    )
    decision_realtime_recalibration_event_threshold: int = Field(
        default=5,
        ge=1,
        le=500,
        description="Rolling recalibration trigger after N event-driven recommendations",
    )
    decision_realtime_recalibration_interval_minutes: int = Field(
        default=30,
        ge=1,
        le=1440,
        description="Rolling recalibration trigger after max elapsed minutes",
    )
    decision_realtime_calibration_refresh_interval_minutes: int = Field(
        default=15,
        ge=1,
        le=1440,
        description="Live calibration/drift refresh cadence in minutes",
    )
    decision_realtime_snapshot_days: int = Field(
        default=30,
        ge=1,
        le=365,
        description="Historical window days for live calibration/drift snapshots",
    )

    def get_decision_engine_config(self) -> DecisionEngineConfig:
        allowed_timeframes = [x.strip().lower() for x in self.decision_engine_allowed_timeframes.split(",") if x.strip()]
        return DecisionEngineConfig(
            default_prediction_weight=self.decision_engine_default_prediction_weight,
            default_risk_weight=self.decision_engine_default_risk_weight,
            default_buy_sell_confidence_threshold=self.decision_engine_default_buy_sell_confidence_threshold,
            default_wait_confidence_threshold=self.decision_engine_default_wait_confidence_threshold,
            default_position_size_multiplier=self.decision_engine_default_position_size_multiplier,
            default_per_action_multiplier=self.decision_engine_default_per_action_multiplier,
            recalibration_stale_hours=self.decision_engine_recalibration_stale_hours,
            recalibration_min_closed_samples=self.decision_engine_recalibration_min_closed_samples,
            recalibration_min_group_samples=self.decision_engine_recalibration_min_group_samples,
            formula_base_prediction_weight=self.decision_engine_formula_base_prediction_weight,
            formula_win_rate_center=self.decision_engine_formula_win_rate_center,
            formula_prediction_gap_coeff=self.decision_engine_formula_prediction_gap_coeff,
            formula_prediction_wr_coeff=self.decision_engine_formula_prediction_wr_coeff,
            formula_prediction_weight_min=self.decision_engine_formula_prediction_weight_min,
            formula_prediction_weight_max=self.decision_engine_formula_prediction_weight_max,
            formula_threshold_base=self.decision_engine_formula_threshold_base,
            formula_threshold_wr_coeff=self.decision_engine_formula_threshold_wr_coeff,
            formula_threshold_gap_coeff=self.decision_engine_formula_threshold_gap_coeff,
            formula_threshold_min=self.decision_engine_formula_threshold_min,
            formula_threshold_max=self.decision_engine_formula_threshold_max,
            formula_wait_threshold_delta=self.decision_engine_formula_wait_threshold_delta,
            formula_wait_threshold_floor=self.decision_engine_formula_wait_threshold_floor,
            formula_size_base=self.decision_engine_formula_size_base,
            formula_size_wr_coeff=self.decision_engine_formula_size_wr_coeff,
            formula_size_min=self.decision_engine_formula_size_min,
            formula_size_max=self.decision_engine_formula_size_max,
            per_action_multiplier_min=self.decision_engine_per_action_multiplier_min,
            per_action_multiplier_max=self.decision_engine_per_action_multiplier_max,
            drift_confidence_shift_threshold=self.decision_engine_drift_confidence_shift_threshold,
            drift_win_rate_shift_threshold=self.decision_engine_drift_win_rate_shift_threshold,
            drift_ece_shift_threshold=self.decision_engine_drift_ece_shift_threshold,
            drift_min_total_days=self.decision_engine_drift_min_total_days,
            drift_min_split_days=self.decision_engine_drift_min_split_days,
            calibration_bins_min=self.decision_engine_calibration_bins_min,
            calibration_bins_max=self.decision_engine_calibration_bins_max,
            explainability_high_confidence_threshold=self.decision_engine_explainability_high_confidence_threshold,
            explainability_low_confidence_threshold=self.decision_engine_explainability_low_confidence_threshold,
            risk_gate_blocked_score_threshold=self.decision_engine_risk_gate_blocked_score_threshold,
            risk_gate_near_exposure_ratio=self.decision_engine_risk_gate_near_exposure_ratio,
            risk_gate_high_score_threshold=self.decision_engine_risk_gate_high_score_threshold,
            risk_gate_size_reduction_multiplier=self.decision_engine_risk_gate_size_reduction_multiplier,
            risk_gate_low_confidence_wait_threshold=self.decision_engine_risk_gate_low_confidence_wait_threshold,
            allowed_timeframes=allowed_timeframes,
        )

    def get_risk_config(self) -> RiskConfig:
        return RiskConfig(
            gate_blocked_score_threshold=self.decision_engine_risk_gate_blocked_score_threshold,
            gate_high_score_threshold=self.decision_engine_risk_gate_high_score_threshold,
            gate_near_exposure_ratio=self.decision_engine_risk_gate_near_exposure_ratio,
            gate_size_reduction_multiplier=self.decision_engine_risk_gate_size_reduction_multiplier,
            gate_low_confidence_wait_threshold=self.decision_engine_risk_gate_low_confidence_wait_threshold,
            outcome_auto_resolve_max_candle_age_minutes=self.decision_outcome_auto_resolve_max_candle_age_minutes,
        )

    def get_realtime_config(self) -> RealtimeConfig:
        return RealtimeConfig(
            enabled=self.decision_realtime_enabled,
            timeframe=self.decision_realtime_timeframe,
            max_users_per_symbol=self.decision_realtime_max_users_per_symbol,
            min_refresh_interval_seconds=self.decision_realtime_min_refresh_interval_seconds,
            recalibration_event_threshold=self.decision_realtime_recalibration_event_threshold,
            recalibration_interval_minutes=self.decision_realtime_recalibration_interval_minutes,
            calibration_refresh_interval_minutes=self.decision_realtime_calibration_refresh_interval_minutes,
            snapshot_days=self.decision_realtime_snapshot_days,
        )

    def get_rag_config(self) -> RagConfig:
        return RagConfig(
            chunk_size_tokens=self.rag_chunk_size_tokens,
            chunk_overlap_tokens=self.rag_chunk_overlap_tokens,
            retention_days=self.rag_retention_days,
            hybrid_vector_weight=self.rag_hybrid_vector_weight,
            hybrid_keyword_weight=self.rag_hybrid_keyword_weight,
            hybrid_freshness_weight=self.rag_hybrid_freshness_weight,
            reranker_enabled=self.rag_reranker_enabled,
            reranker_model_name=self.rag_reranker_model_name,
            reranker_pool_size=self.rag_reranker_pool_size,
            scheduler_ingestion_enabled=self.scheduler_rag_ingestion_enabled,
        )

    def get_alerts_config(self) -> AlertsConfig:
        return AlertsConfig(
            delivery_retry_max_attempts=self.decision_alert_delivery_retry_max_attempts,
            delivery_retry_backoff_seconds=self.decision_alert_delivery_retry_backoff_seconds,
            webhook_timeout_seconds=self.decision_alert_webhook_timeout_seconds,
            email_enabled=self.decision_alert_email_enabled,
            email_smtp_host=self.decision_alert_email_smtp_host,
            email_smtp_port=self.decision_alert_email_smtp_port,
            email_smtp_username=self.decision_alert_email_smtp_username,
            email_smtp_password=self.decision_alert_email_smtp_password,
            email_from=self.decision_alert_email_from,
            email_use_starttls=self.decision_alert_email_use_starttls,
            email_use_ssl=self.decision_alert_email_use_ssl,
        )

    model_config = {
        "env_file": [
            str(Path(__file__).parent.parent / ".env"),
            str(Path(__file__).parent.parent.parent / ".env"),
        ],
        "env_file_encoding": "utf-8",
        # Allow extra fields in .env (like comments or unused vars)
        "extra": "ignore", 
        "protected_namespaces": (),
    }


# Singleton instance
settings = Settings()

# Startup guardrails: fail fast if domain settings are inconsistent.
settings.get_decision_engine_config()
settings.get_risk_config()
settings.get_realtime_config()
settings.get_rag_config()
settings.get_alerts_config()
