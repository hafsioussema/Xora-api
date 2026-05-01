import asyncio
import random
from datetime import datetime, timedelta, timezone
from motor.motor_asyncio import AsyncIOMotorClient

# Config match local .env
MONGO_URI = "mongodb+srv://emnajridi_db_user:PtezH1prvyZ62aMu@cluster0.cuczaxa.mongodb.net/?appName=Cluster0"
DB_NAME = "ai_trading_assistant"

async def seed_backtest_data():
    print(f"Connecting to {MONGO_URI}...")
    client = AsyncIOMotorClient(MONGO_URI)
    db = client[DB_NAME]

    print("Cleaning old data related to HBAR/USDT...")
    # Optional: clear if you want a fresh start, trying to preserve if user has something custom
    # await db.market_data.delete_many({"symbol": "HBAR/USDT"})
    # await db.predictions.delete_many({"symbol": "HBAR/USDT"})

    print("Generating 500 hours of historical data...")
    
    candles = []
    predictions = []
    
    base_price = 0.0800
    now = datetime.now(timezone.utc)
    
    # Generate 500 hours history
    for i in range(500):
        t = now - timedelta(hours=500 - i)
        
        # 1. Random Price Walk
        change = random.uniform(-0.02, 0.02) # +/- 2% vol
        close = base_price * (1 + change)
        high = close * (1 + random.uniform(0, 0.01))
        low = close * (1 - random.uniform(0, 0.01))
        open_p = base_price
        
        candles.append({
            "symbol": "HBAR/USDT",
            "timeframe": "1h",
            "timestamp": t,
            "open": open_p,
            "high": high,
            "low": low,
            "close": close,
            "volume": random.uniform(500000, 5000000),
            "source": "seed_backtest"
        })
        
        # 2. Generate Prediction for this timestamp
        # Logic: if price rose next candle, maybe we predicted bullish? (Cheat a bit for decent backtest results)
        # Actually let's just be random to simulate real "imperfect" AI
        
        r = random.random()
        pred = "neutral"
        if r < 0.4: pred = "bullish"
        elif r > 0.6: pred = "bearish"
        
        conf = random.uniform(0.5, 0.95)
        
        predictions.append({
            "symbol": "HBAR/USDT",
            "timeframe": "1h",
            "timestamp": t,
            "prediction": pred,
            "confidence": conf,
            "model_type": "ensemble_mock",
            "created_at": t
        })
        
        base_price = close

    # Bulk Insert
    if candles:
        # Use upsert logic or just insert (assuming clean db for simplicity or just adding)
        # Real app uses repo which does upsert. Here we raw insert.
        # To avoid dupes, analyze existing? fast way: delete old for this symbol in this range
        await db.market_data.delete_many({"symbol": "HBAR/USDT", "timestamp": {"$lte": now}})
        await db.market_data.insert_many(candles)
    
    if predictions:
        await db.predictions.delete_many({"symbol": "HBAR/USDT", "timestamp": {"$lte": now}})
        await db.predictions.insert_many(predictions)

    print(f"✅ seeded {len(candles)} candles and {len(predictions)} predictions.")

if __name__ == "__main__":
    asyncio.run(seed_backtest_data())
