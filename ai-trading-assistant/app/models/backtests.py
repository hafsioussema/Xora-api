"""
Backtest document schemas.
"""
from datetime import datetime
from typing import Literal, Optional
from pydantic import BaseModel, Field


class BacktestParameters(BaseModel):
    """Strategy parameters used in the backtest."""

    stop_loss_pct: float = Field(default=2.0, ge=0.1, le=20.0)
    take_profit_pct: float = Field(default=5.0, ge=0.1, le=50.0)
    min_confidence: float = Field(
        default=0.5, ge=0.0, le=1.0,
        description="Minimum prediction confidence to enter a trade",
    )
    initial_capital: float = Field(default=10000.0, gt=0)
    fee_bps: float = Field(
        default=10.0, ge=0.0, le=200.0,
        description="Trading fee in basis points per side (mandatory execution cost)",
    )
    train_window: int = Field(
        default=200, ge=20,
        description="Walk-forward training window (bars)",
    )
    test_window: int = Field(
        default=50, ge=5,
        description="Walk-forward test window (bars)",
    )
    backtest_mode: Literal["strict", "assisted"] = Field(
        default="assisted",
        description="strict = no fallbacks, fail fast; assisted = auto-fallback to indicators/fetch",
    )
    intrabar_sequence: Literal["auto", "conservative", "optimistic"] = Field(
        default="auto",
        description="Intrabar tick sequence for OHLC evaluation",
    )
    extra: dict[str, float | int | str] = Field(default_factory=dict)


class TradeRecord(BaseModel):
    """A single simulated trade."""

    entry_time: datetime | None = None
    exit_time: datetime | None = None
    direction: Literal["long", "short"]
    entry_price: float
    exit_price: float
    pnl_pct: float
    exit_reason: str = ""
    bars_held: int = 0
    entry_confidence: float | None = None


class BacktestResults(BaseModel):
    """Performance metrics from a completed backtest."""

    # Trade metrics
    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    win_rate: float = 0.0
    avg_win_pct: float = 0.0
    avg_loss_pct: float = 0.0
    best_trade_pct: float = 0.0
    worst_trade_pct: float = 0.0
    profit_factor: float = 0.0
    expectancy: float = 0.0
    total_return_pct: float = 0.0

    # Risk metrics
    sharpe_ratio: float = 0.0
    sortino_ratio: float = 0.0
    annualized_return_pct: float = 0.0
    max_drawdown_pct: float = 0.0
    max_drawdown_duration_bars: int = 0

    # Equity
    final_equity: float = 0.0
    peak_equity: float = 0.0

    # Walk-forward
    walk_forward_folds: int = 0
    per_fold_results: list[dict] = Field(default_factory=list)
    confidence_reliability: list[dict] = Field(default_factory=list)


class BacktestDocument(BaseModel):
    """Full backtest record stored in MongoDB."""

    backtest_id: str
    strategy_name: str
    symbol: str = Field(..., examples=["HBAR/USDT"])
    timeframe: str = Field(default="1h")
    start_date: datetime
    end_date: datetime
    parameters: BacktestParameters = Field(default_factory=BacktestParameters)
    results: BacktestResults = Field(default_factory=BacktestResults)
    trades: list[TradeRecord] = Field(default_factory=list)
    equity_curve: list[dict] = Field(
        default_factory=list,
        description="[{timestamp, equity, drawdown_pct}, ...]",
    )
    data_points_used: int = 0
    predictions_used: int = 0
    backtest_mode: Literal["strict", "assisted"] = "assisted"
    fallback_used: list[str] = Field(default_factory=list)
    status: Literal["pending", "running", "completed", "failed"] = "pending"
    error_message: str | None = None
    created_at: datetime = Field(default_factory=datetime.utcnow)
    completed_at: datetime | None = None


class BacktestRunRequest(BaseModel):
    """Request body to launch a new backtest."""

    user_id: str | None = Field(default=None)
    strategy_name: str = Field(
        default="ml_prediction",
        examples=["ml_prediction"],
    )
    symbol: str = Field(default="HBAR/USDT")
    timeframe: str = Field(default="1h")
    start_date: datetime | None = Field(
        default=None,
        description="If None, use all available data",
    )
    end_date: datetime | None = Field(
        default=None,
        description="If None, use data up to now",
    )
    parameters: BacktestParameters = Field(default_factory=BacktestParameters)
    symbol: str = Field(default="HBAR/USDT")
    timeframe: str = Field(default="1h")
    start_date: datetime | None = Field(
        default=None,
        description="If None, use all available data",
    )
    end_date: datetime | None = Field(
        default=None,
        description="If None, use data up to now",
    )
    parameters: BacktestParameters = Field(default_factory=BacktestParameters)
    walk_forward: bool = Field(
        default=True,
        description="Use walk-forward validation (prevents data leakage)",
    )


class BacktestCompareRequest(BaseModel):
    """Request body to compare multiple backtest results."""

    backtest_ids: list[str] = Field(min_length=2, max_length=10)


class BacktestOptimizeRequest(BaseModel):
    """Request body to run a grid search optimization."""

    user_id: str | None = Field(default=None)
    strategy_name: str = Field(
        default="ml_prediction",
        examples=["ml_prediction"],
    )
    symbol: str = Field(default="HBAR/USDT")
    timeframe: str = Field(default="1h")
    start_date: datetime | None = Field(default=None)
    end_date: datetime | None = Field(default=None)
    stop_loss_pct_range: list[float] = Field(default=[1.0, 2.0, 3.0])
    take_profit_pct_range: list[float] = Field(default=[2.0, 5.0, 10.0])
    walk_forward: bool = Field(default=True)
