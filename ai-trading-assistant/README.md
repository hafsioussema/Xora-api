# AI Trading Assistant

Hedera-based AI Trading Assistant — FastAPI + MongoDB backend.

## Quick Start

```bash
# 1. Create virtual environment
python -m venv venv
venv\Scripts\activate       # Windows
# source venv/bin/activate  # macOS/Linux

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure environment
copy .env.example .env
# Edit .env with your MongoDB URI, API keys, etc.

# 4. Start the server
uvicorn app.main:app --reload --port 8000
```

Open **http://localhost:8000/docs** for Swagger UI.

## Architecture

```
app/
├── core/           # Database, Redis, exceptions
├── models/         # Pydantic document schemas
├── repositories/   # MongoDB data access layer
├── services/       # Business logic
├── routers/        # FastAPI API routes
└── tasks/          # Background scheduler
```

## API Endpoints

| Prefix | Module |
|---|---|
| `/api/v1/data` | Data Collector |
| `/api/v1/features` | Feature Engineering |
| `/api/v1/ml` | ML Engine (placeholder) |
| `/api/v1/risk` | Risk Management |
| `/api/v1/backtest` | Backtesting |
| `/api/v1/explain` | Explanation Layer |
| `/api/v1/monitoring` | Monitoring |

## MongoDB Collections

- `market_data` (time-series) — OHLCV candles
- `onchain_metrics` (time-series) — Hedera network metrics
- `sentiment_data` (time-series) — Social/news sentiment
- `features` — Computed feature vectors
- `predictions` — ML model outputs
- `backtests` — Strategy simulation results
- `alerts` — Risk/system alerts
