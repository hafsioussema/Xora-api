from pydantic_settings import BaseSettings
from pydantic import Field
from pathlib import Path

from app.config.domain import (
    DecisionEngineConfig,
    RiskConfig,
    RealtimeConfig,
    RagConfig,
    AlertsConfig
)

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
    cors_allowed_methods: str = Field(
        default="GET,POST,PUT,PATCH,DELETE,OPTIONS",
        description="Comma-separated list of allowed CORS methods",
    )
    cors_allowed_headers: str = Field(
        default="Authorization,Content-Type,X-Auth-Token,X-User-Id,X-Correlation-Id",
        description="Comma-separated list of allowed CORS request headers",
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
    gemini_api_key: str = Field(
        default="",
        description="Google Gemini API key",
    )
    gemini_model: str = Field(
        default="gemini-2.0-flash",
        description="Gemini model to use (e.g., gemini-2.0-flash, gemini-1.5-pro)",
    )
    gemini_enabled: bool = Field(
        default=True,
        description="Enable Gemini for chat agent (fallback to local if disabled/fails)",
    )
    gemini_fallback_model: str = Field(
        default="gemini-1.5-flash",
        description="Lower-cost fallback Gemini model used under budget pressure",
    )
    llm_default_workspace_id: str = Field(
        default="trading-assistant",
        description="Workspace attribution key for LLM usage ledger",
    )
    llm_default_tenant_id: str = Field(
        default="default-tenant",
        description="Tenant attribution key for LLM usage ledger",
    )
    llm_cost_per_1k_prompt_tokens_usd: float = Field(
        default=0.0001,
        ge=0.0,
        description="Estimated USD cost per 1k prompt tokens for primary Gemini model",
    )
    llm_cost_per_1k_completion_tokens_usd: float = Field(
        default=0.0003,
        ge=0.0,
        description="Estimated USD cost per 1k completion tokens for primary Gemini model",
    )
    llm_soft_quota_user_daily_usd: float = Field(
        default=2.0,
        ge=0.0,
        description="Soft daily per-user LLM budget in USD",
    )
    llm_hard_quota_user_daily_usd: float = Field(
        default=5.0,
        ge=0.0,
        description="Hard daily per-user LLM budget in USD",
    )
    llm_soft_quota_tenant_daily_usd: float = Field(
        default=50.0,
        ge=0.0,
        description="Soft daily per-tenant LLM budget in USD",
    )
    llm_hard_quota_tenant_daily_usd: float = Field(
        default=100.0,
        ge=0.0,
        description="Hard daily per-tenant LLM budget in USD",
    )
    llm_soft_quota_workspace_daily_usd: float = Field(
        default=100.0,
        ge=0.0,
        description="Soft daily per-workspace LLM budget in USD",
    )
    llm_hard_quota_workspace_daily_usd: float = Field(
        default=200.0,
        ge=0.0,
        description="Hard daily per-workspace LLM budget in USD",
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
        default=0.6,
        description="Hybrid retrieval weight for vector similarity",
    )
    rag_hybrid_keyword_weight: float = Field(
        default=0.3,
        description="Hybrid retrieval weight for keyword relevance",
    )
    rag_hybrid_freshness_weight: float = Field(
        default=0.1,
        description="Hybrid retrieval weight for recency/freshness",
    )
    rag_reranker_enabled: bool = Field(
        default=False,
        description="Enable cross-encoder reranker for retrieved chunks",
    )
    rag_reranker_model_name: str = Field(
        default="cross-encoder/ms-marco-MiniLM-L-6-v2",
        description="Model used by reranker when enabled",
    )
    rag_reranker_pool_size: int = Field(
        default=20,
        description="Candidate pool size before reranking",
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
        description="Enable Pinecone as retrieval backend",
    )
    rag_pinecone_primary_ratio: int = Field(
        default=100,
        description="Percentage of queries routed to Pinecone (0-100) for canary rollout",
    )
    rag_pinecone_shadow_read_enabled: bool = Field(
        default=True,
        description="Enable shadow-read metrics collection",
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
    data_collection_interval_minutes: int = Field(default=10)
    weekly_report_scheduler_enabled: bool = Field(
        default=False,
        description="Enable periodic weekly analytics report generation job",
    )
    weekly_report_scheduler_day_of_week: str = Field(
        default="mon",
        description="UTC day-of-week for weekly report cron trigger",
    )
    weekly_report_scheduler_hour_utc: int = Field(
        default=0,
        description="UTC hour for weekly report cron trigger",
    )
    weekly_report_scheduler_minute_utc: int = Field(
        default=0,
        description="UTC minute for weekly report cron trigger",
    )
    weekly_report_lookback_days: int = Field(
        default=7,
        description="Lookback window used for generated weekly reports",
    )

    # ── Staleness Watchdog ──────────────────────────────────
    staleness_watchdog_enabled: bool = Field(
        default=True,
        description="Enable independent staleness watchdog loop (survives APScheduler crashes)",
    )
    staleness_watchdog_check_interval_seconds: int = Field(
        default=120,
        ge=30,
        le=600,
        description="How often the watchdog checks data freshness (seconds)",
    )
    staleness_market_max_age_seconds: int = Field(
        default=1200,
        ge=120,
        le=7200,
        description="Market data older than this triggers emergency collection (seconds)",
    )
    staleness_prediction_max_age_seconds: int = Field(
        default=1800,
        ge=300,
        le=7200,
        description="Predictions older than this triggers full pipeline re-run (seconds)",
    )

    # ── Scheduler Heartbeat ────────────────────────────────
    scheduler_heartbeat_interval_seconds: int = Field(
        default=60,
        ge=10,
        le=300,
        description="Scheduler heartbeat write interval (seconds)",
    )
    scheduler_heartbeat_max_age_seconds: int = Field(
        default=180,
        ge=60,
        le=600,
        description="Missing heartbeat older than this means scheduler is dead",
    )

    # ── Auto-start WebSocket ───────────────────────────────
    realtime_auto_start_symbols: str = Field(
        default="HBAR/USDT",
        description="Comma-separated symbols to auto-start WebSocket monitoring on boot",
    )


    training_random_state: int | None = Field(
        default=None,
        description="Optional random seed for train/test split and model training",
    )
    training_cv_folds: int = Field(
        default=3,
        description="Number of stratified cross-validation folds",
    )
    drift_zscore_threshold: float = Field(
        default=3.0,
        description="Absolute z-score threshold used for basic feature drift alerts",
    )
    training_min_samples: int = Field(
        default=200,
        description="Minimum labeled samples required to train (scales with feature count)",
    )
    training_feature_selection_enabled: bool = Field(
        default=True,
        description="Enable importance-based feature pruning before final training",
    )
    training_feature_selection_min_importance: float = Field(
        default=0.01,
        description="Minimum relative importance threshold to keep a feature (0.01 = 1%)",
    )
    ml_model_pinning_enforced: bool = Field(
        default=True,
        description="Require active model versions to be explicitly pinned before inference",
    )
    ml_allow_unpinned_fallback: bool = Field(
        default=True,
        description="Allow latest active model fallback when no pinned version exists",
    )
    ml_dataset_snapshot_max_rows: int = Field(
        default=2000,
        description="Maximum rows persisted in dataset snapshots for training auditability",
    )
    ml_confidence_min_trade_threshold: float = Field(
        default=0.55,
        ge=0.0,
        le=1.0,
        description="Minimum blended confidence required for non-wait recommendations",
    )
    ml_risk_score_block_threshold: float = Field(
        default=85.0,
        ge=0.0,
        le=100.0,
        description="Risk score threshold above which execution is blocked",
    )
    ml_offline_online_degradation_threshold: float = Field(
        default=0.10,
        ge=0.0,
        le=1.0,
        description="Minimum absolute accuracy gap to flag online degradation",
    )
    ml_offline_online_eval_window: int = Field(
        default=150,
        ge=20,
        le=2000,
        description="Number of latest evaluated predictions used for online accuracy",
    )
    strategy_parse_min_confidence: float = Field(
        default=0.6,
        ge=0.0,
        le=1.0,
        description="Minimum confidence required to allow NL strategy parse-and-run execution",
    )
    chat_tool_allowlist_strict: bool = Field(
        default=True,
        description="Enforce strict tool-call allowlist and argument validation for chat inference",
    )
    retention_chat_history_days: int = Field(
        default=30,
        ge=1,
        le=3650,
        description="Retention period for chat history documents",
    )
    retention_decision_history_days: int = Field(
        default=365,
        ge=7,
        le=3650,
        description="Retention period for decision history documents",
    )
    retention_model_artifacts_days: int = Field(
        default=365,
        ge=7,
        le=3650,
        description="Retention period for model artifacts and metadata",
    )

    # ── Backtesting Enhancements ────────────────────────────
    backtest_default_position_sizing: str = Field(
        default="full",
        description="Position sizing mode: 'full', 'fixed_fraction', or 'kelly'",
    )
    backtest_default_position_fraction: float = Field(
        default=0.1,
        description="Fraction of equity per trade when using fixed_fraction sizing (0.1 = 10%)",
    )
    backtest_default_latency_ms: int = Field(
        default=0,
        description="Simulated execution latency in ms (0 = disabled). Adds price drift to entries.",
    )

    # ── Live Prediction Accuracy Tracking ───────────────────
    prediction_accuracy_tracking_enabled: bool = Field(
        default=True,
        description="Enable post-hoc prediction accuracy evaluation",
    )
    prediction_accuracy_tracking_horizon: int = Field(
        default=1,
        description="Number of periods ahead to evaluate prediction accuracy",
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
    decision_engine_feedback_profile_lookback_days: int = Field(default=30, ge=1, le=365)
    decision_engine_feedback_profile_stale_hours: int = Field(default=2, ge=1, le=168)
    decision_engine_feedback_min_closed_samples: int = Field(default=6, ge=1, le=2000)
    decision_engine_feedback_calibration_penalty_coeff: float = Field(default=0.35, ge=0.0, le=2.0)
    decision_engine_feedback_action_win_rate_coeff: float = Field(default=0.20, ge=0.0, le=2.0)
    decision_engine_feedback_threshold_wr_coeff: float = Field(default=0.10, ge=0.0, le=2.0)
    decision_engine_feedback_threshold_calibration_coeff: float = Field(default=0.10, ge=0.0, le=2.0)
    decision_engine_feedback_max_confidence_delta: float = Field(default=0.15, ge=0.0, le=0.5)
    decision_engine_memory_rag_enabled: bool = Field(default=True)
    decision_engine_memory_rag_lookback_days: int = Field(default=90, ge=1, le=3650)
    decision_engine_memory_rag_min_samples: int = Field(default=6, ge=1, le=5000)
    decision_engine_memory_rag_min_win_rate_for_trade: float = Field(default=0.42, ge=0.0, le=1.0)
    decision_engine_memory_rag_confidence_coeff: float = Field(default=0.30, ge=0.0, le=2.0)
    decision_engine_memory_rag_size_coeff: float = Field(default=0.80, ge=0.0, le=3.0)
    decision_engine_memory_rag_max_confidence_delta: float = Field(default=0.12, ge=0.0, le=0.5)
    decision_engine_memory_rag_size_multiplier_min: float = Field(default=0.50, ge=0.0, le=3.0)
    decision_engine_memory_rag_size_multiplier_max: float = Field(default=1.50, ge=0.0, le=5.0)
    decision_engine_memory_rag_similarity_threshold: float = Field(default=0.25, ge=0.0, le=1.0)
    decision_engine_memory_rag_examples_limit: int = Field(default=5, ge=1, le=50)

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
        default=5,
        description="Max recommendation requests per window per user",
    )
    decision_recommend_rate_limit_window_seconds: int = Field(
        default=60,
        description="Rate limit window size in seconds",
    )
    decision_recommend_use_server_portfolio_context: bool = Field(
        default=True,
        description="Fetch real portfolio data for position sizing",
    )
    decision_outcome_auto_resolve_max_candle_age_minutes: int = Field(
        default=1440,
        description="Expiry for outcomes (24h)",
    )
    decision_outcome_scheduler_enabled: bool = Field(
        default=True,
        description="Enable periodic auto-resolution job for decision outcomes",
    )
    decision_outcome_scheduler_interval_minutes: int = Field(
        default=5,
        description="Scheduler interval for decision outcome auto-resolution",
    )
    decision_outcome_auto_resolve_lookback_hours: int = Field(
        default=72,
        description="Lookback horizon for pending decision outcome resolution",
    )
    decision_outcome_auto_resolve_limit: int = Field(
        default=300,
        description="Maximum pending decisions processed per scheduler run",
    )

    # ── Decision Engine Real-time Orchestration ───────────
    decision_realtime_enabled: bool = Field(
        default=True,
        description="Enable event-driven realtime decision refreshes",
    )
    decision_realtime_timeframe: str = Field(
        default="1h",
        description="Primary timeframe used for realtime refresh triggers",
    )
    decision_realtime_max_users_per_symbol: int = Field(
        default=50,
        description="Max users processed per symbol in realtime loop",
    )
    decision_realtime_min_refresh_interval_seconds: int = Field(
        default=30,
        description="Minimum refresh interval per user/symbol/timeframe",
    )
    decision_realtime_recalibration_event_threshold: int = Field(
        default=5,
        description="Recalibration trigger after N realtime events",
    )
    decision_realtime_recalibration_interval_minutes: int = Field(
        default=30,
        description="Recalibration trigger interval in minutes",
    )
    decision_realtime_calibration_refresh_interval_minutes: int = Field(
        default=15,
        description="Live calibration refresh cadence in minutes",
    )
    decision_realtime_snapshot_days: int = Field(
        default=30,
        description="Historical window in days for realtime snapshots",
    )

    # ── Alerts & Notifications ─────────────────────────────
    decision_alert_delivery_retry_max_attempts: int = Field(
        default=3,
        description="Max retry attempts for alert delivery",
    )
    decision_alert_delivery_retry_backoff_seconds: float = Field(
        default=1.5,
        description="Linear backoff between alert retries in seconds",
    )
    decision_alert_webhook_timeout_seconds: float = Field(
        default=8.0,
        description="Webhook delivery timeout in seconds",
    )
    decision_alert_email_enabled: bool = Field(
        default=False,
        description="Enable SMTP email delivery adapter",
    )
    decision_alert_email_smtp_host: str = Field(default="")
    decision_alert_email_smtp_port: int = Field(default=587)
    decision_alert_email_smtp_username: str = Field(default="")
    decision_alert_email_smtp_password: str = Field(default="")
    decision_alert_email_from: str = Field(default="")
    decision_alert_email_use_starttls: bool = Field(default=True)
    decision_alert_email_use_ssl: bool = Field(default=False)
    decision_alert_telegram_bot_token: str = Field(default="")

    # ── Decision Event Bus ──────────────────────────────────
    decision_event_bus_use_redis: bool = Field(
        default=True,
        description="Enable Redis-backed fanout for realtime decision events",
    )
    decision_event_bus_channel: str = Field(
        default="decision_events",
        description="Redis pub/sub channel for decision realtime events",
    )

    # ── Correlation Analysis ────────────────────────────
    decision_correlation_reference_assets: str = Field(
        default="BTC/USDT,ETH/USDT,SOL/USDT",
        description="Symbols used for market correlation checks",
    )
    decision_correlation_high_threshold: float = Field(
        default=0.85,
        description="Threshold to trigger high correlation warning",
    )
    decision_correlation_penalty_coeff: float = Field(
        default=0.2,
        description="Weight penalty multiplier for highly correlated assets",
    )
    decision_correlation_penalty_floor: float = Field(
        default=0.5,
        description="Minimum weight multiplier after correlation penalty",
    )
    decision_correlation_lookback_candles: int = Field(
        default=100,
        description="Candles used for correlation calculation",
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
            feedback_profile_lookback_days=self.decision_engine_feedback_profile_lookback_days,
            feedback_profile_stale_hours=self.decision_engine_feedback_profile_stale_hours,
            feedback_min_closed_samples=self.decision_engine_feedback_min_closed_samples,
            feedback_calibration_penalty_coeff=self.decision_engine_feedback_calibration_penalty_coeff,
            feedback_action_win_rate_coeff=self.decision_engine_feedback_action_win_rate_coeff,
            feedback_threshold_wr_coeff=self.decision_engine_feedback_threshold_wr_coeff,
            feedback_threshold_calibration_coeff=self.decision_engine_feedback_threshold_calibration_coeff,
            feedback_max_confidence_delta=self.decision_engine_feedback_max_confidence_delta,
            memory_rag_enabled=self.decision_engine_memory_rag_enabled,
            memory_rag_lookback_days=self.decision_engine_memory_rag_lookback_days,
            memory_rag_min_samples=self.decision_engine_memory_rag_min_samples,
            memory_rag_min_win_rate_for_trade=self.decision_engine_memory_rag_min_win_rate_for_trade,
            memory_rag_confidence_coeff=self.decision_engine_memory_rag_confidence_coeff,
            memory_rag_size_coeff=self.decision_engine_memory_rag_size_coeff,
            memory_rag_max_confidence_delta=self.decision_engine_memory_rag_max_confidence_delta,
            memory_rag_size_multiplier_min=self.decision_engine_memory_rag_size_multiplier_min,
            memory_rag_size_multiplier_max=self.decision_engine_memory_rag_size_multiplier_max,
            memory_rag_similarity_threshold=self.decision_engine_memory_rag_similarity_threshold,
            memory_rag_examples_limit=self.decision_engine_memory_rag_examples_limit,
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
            telegram_bot_token=self.decision_alert_telegram_bot_token,
        )

    model_config = {
        "env_file": [
            str(Path(__file__).parent.parent.parent / ".env"),
            str(Path(__file__).parent.parent.parent.parent / ".env"),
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
