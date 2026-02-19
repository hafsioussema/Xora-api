"""
Seed Market Data Script
Populates the MongoDB with 200 hours of HBAR/USDT candles and mock Analysis data.
Run this to make the frontend visualize data immediately.
"""
import asyncio
import os
import random
from datetime import datetime, timedelta, timezone
from motor.motor_asyncio import AsyncIOMotorClient

# Config locally
MONGO_URI = "mongodb+srv://emnajridi_db_user:PtezH1prvyZ62aMu@cluster0.cuczaxa.mongodb.net/?appName=Cluster0"
DB_NAME = "ai_trading_assistant"

async def seed():
    print(f"Connecting to {MONGO_URI}...")
    client = AsyncIOMotorClient(MONGO_URI)
    db = client[DB_NAME]
    
    print("Clearing old data...")
    # Optional: await db.market_data.delete_many({})
    # Optional: await db.analysis_results.delete_many({})

    # 1. Seed Candles (HBAR/USDT 1h)
    print("Seeding 200 candles for HBAR/USDT...")
    candles = []
    base_price = 0.1800
    now = datetime.now(timezone.utc)
    
    for i in range(200):
        # 200 hours ago -> now
        t = now - timedelta(hours=200 - i)
        
        # Random walk
        change = random.uniform(-0.005, 0.005)
        close = base_price * (1 + change)
        high = close * (1 + random.uniform(0, 0.002))
        low = close * (1 - random.uniform(0, 0.002))
        open_p = base_price # strict simplified
        vol = random.uniform(1000000, 5000000)
        
        candles.append({
            "symbol": "HBAR/USDT",
            "timeframe": "1h",
            "timestamp": t,
            "open": open_p,
            "high": high,
            "low": low,
            "close": close,
            "volume": vol,
            "source": "seed"
        })
        base_price = close

    if candles:
        await db.market_data.insert_many(candles)
        print(f"✅ Inserted {len(candles)} candles. Current price: ${base_price:.4f}")

    # 2. Seed Analysis (Prediction, Risk, Explanation)
    print("Seeding latest analysis...")
    
    # Prediction
    await db.analysis_results.insert_one({
        "symbol": "HBAR/USDT",
        "timeframe": "1h",
        "timestamp": now,
        "type": "prediction",
        "data": {
            "prediction": "bullish",
            "confidence": 0.85,
            "model_type": "ensemble_v1",
            "predicted_price": base_price * 1.05
        }
    })
    
    # Risk
    await db.analysis_results.insert_one({
        "symbol": "HBAR/USDT",
        "timeframe": "1h",
        "timestamp": now,
        "type": "risk",
        "data": {
            "risk_score": 3.5,
            "risk_level": "low",
            "position_sizing": {"position_size": 1500, "max_alloc": 0.1},
            "stop_loss": {"stop_loss_price": base_price * 0.95},
            "drawdown": {"max_drawdown": 0.02}
        }
    })
    
    # Explanation
    await db.analysis_results.insert_one({
        "symbol": "HBAR/USDT",
        "timeframe": "1h",
        "timestamp": now,
        "type": "explanation",
        "data": {
            "narrative": "HBAR is showing strong momentum due to increased network usage and positive sentiment. Technical indicators suggest a breakout above resistance.",
            "feature_importances": [
                {"feature_name": "RSI", "importance": 0.4, "direction": "positive"},
                {"feature_name": "MACD", "importance": 0.3, "direction": "positive"},
                {"feature_name": "Volume", "importance": 0.2, "direction": "positive"},
                {"feature_name": "Volatility", "importance": 0.1, "direction": "negative"}
            ]
        }
    })
    
    print("✅ Analysis data seeded.")
    print("🚀 Done! Refresh the frontend.")

if __name__ == "__main__":
    asyncio.run(seed())
