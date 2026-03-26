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
