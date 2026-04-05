"""
Application configuration using Pydantic Settings.
All values are loaded from environment variables / .env file.
"""
from pydantic_settings import BaseSettings
from pydantic import Field
from pathlib import Path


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

    # ── Redis (optional) ─────────────────────────────────────
    redis_url: str = Field(
        default="redis://localhost:6379/0",
        description="Redis connection URL",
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
    scheduler_rag_ingestion_enabled: bool = Field(
        default=True,
        description="Enable RAG ingestion during periodic scheduler runs",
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

    # ── Scheduler ────────────────────────────────────────────
    scheduler_enabled: bool = Field(default=True)
    data_collection_interval_minutes: int = Field(default=15)

    # ── ML Training & Monitoring ─────────────────────────────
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

    # ── Decisions Rate Limiting & Operations ───────────────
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

    # ── Alerts & Notifications ──────────────────────────
    decision_alert_email_enabled: bool = Field(default=False)
    decision_alert_email_smtp_host: str = Field(default="")
    decision_alert_email_smtp_port: int = Field(default=587)
    decision_alert_email_from: str = Field(default="alerts@promptchain.ai")
    decision_alert_email_smtp_username: str = Field(default="")
    decision_alert_email_smtp_password: str = Field(default="")
    decision_alert_email_use_starttls: bool = Field(default=True)
    decision_alert_email_use_ssl: bool = Field(default=False)
    decision_alert_webhook_timeout_seconds: int = Field(default=10)
    decision_alert_delivery_retry_backoff_seconds: int = Field(default=60)
    decision_alert_delivery_retry_max_attempts: int = Field(default=3)

    # ── Vector Store (RAG) ──────────────────────────────
    rag_pinecone_api_key: str = Field(default="")
    rag_pinecone_index_name: str = Field(default="")
    rag_pinecone_namespace: str = Field(default="")
    rag_reranker_enabled: bool = Field(default=False)
    rag_reranker_model_name: str = Field(default="cross-encoder/ms-marco-MiniLM-L-6-v2")

    # ── Event Bus ───────────────────────────────────────
    decision_event_bus_channel: str = Field(default="decision_events")
    decision_event_bus_use_redis: bool = Field(default=True)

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
    
    def get_decision_engine_config(self) -> "DecisionEngineConfig":
        return DecisionEngineConfig()


from pydantic import BaseModel, model_validator
import typing

if typing.TYPE_CHECKING:
    from .config import DecisionEngineConfig

class DecisionEngineConfig(BaseModel):
    # Weight settings
    default_prediction_weight: float = 0.5
    default_risk_weight: float = 0.5
    default_buy_sell_confidence_threshold: float = 0.7
    default_wait_confidence_threshold: float = 0.5
    default_position_size_multiplier: float = 1.0
    default_per_action_multiplier: float = 1.0
    
    # Recalibration settings
    recalibration_stale_hours: int = 24
    recalibration_min_closed_samples: int = 10
    recalibration_min_group_samples: int = 5
    
    # Adaptive weights formulas
    formula_base_prediction_weight: float = 0.5
    formula_prediction_gap_coeff: float = 1.0
    formula_win_rate_center: float = 0.5
    formula_prediction_wr_coeff: float = 0.5
    formula_prediction_weight_min: float = 0.1
    formula_prediction_weight_max: float = 0.9
    
    formula_threshold_base: float = 0.7
    formula_threshold_wr_coeff: float = 0.2
    formula_threshold_gap_coeff: float = 0.5
    formula_threshold_min: float = 0.4
    formula_threshold_max: float = 0.9
    formula_wait_threshold_delta: float = 0.1
    formula_wait_threshold_floor: float = 0.2
    
    formula_size_base: float = 1.0
    formula_size_wr_coeff: float = 0.5
    formula_size_min: float = 0.1
    formula_size_max: float = 2.0
    
    per_action_multiplier_min: float = 0.1
    per_action_multiplier_max: float = 2.0
    
    # Calibration bins
    calibration_bins_min: int = 5
    calibration_bins_max: int = 20
    
    # Drift
    drift_min_total_days: int = 30
    drift_min_split_days: int = 7
    drift_confidence_shift_threshold: float = 0.1
    drift_win_rate_shift_threshold: float = 0.1
    drift_ece_shift_threshold: float = 0.05

    @model_validator(mode="after")
    def check_weights(self):
        if abs(self.default_prediction_weight + self.default_risk_weight - 1.0) > 1e-6:
            raise ValueError("default prediction and risk weights must sum to 1.0")
        if self.formula_threshold_min >= self.formula_threshold_max:
            raise ValueError("formula_threshold_min must be less than formula_threshold_max")
        return self

# Singleton instance
settings = Settings()
