import asyncio
from motor.motor_asyncio import AsyncIOMotorClient
import uuid
import random
from datetime import datetime, timezone, timedelta

MONGO_URI = "mongodb+srv://emnajridi_db_user:PtezH1prvyZ62aMu@cluster0.cuczaxa.mongodb.net/?appName=Cluster0"

async def seed_data():
    client = AsyncIOMotorClient(MONGO_URI)
    dbs = await client.list_database_names()
    user = None
    user_db = None
    
    target_email = "jridiemna04@gmail.com"
    
    # Find the user across all databases
    for db_name in dbs:
        db = client[db_name]
        cols = await db.list_collection_names()
        if "users" in cols:
            user = await db.users.find_one({"email": target_email})
            if user:
                user_db = db_name
                break
                
    if not user:
        print(f"Could not find user {target_email} in any database.")
        return
        
    user_id = str(user["_id"])
    print(f"Found user {user.get('email', user_id)} in DB: {user_db}")
    
    # We always write social trading data to 'ai_trading_assistant'
    st_db = client["ai_trading_assistant"]

    # Ensure Trader Profile exists and has some stats
    await st_db.trader_profiles.update_one(
        {"user_id": user_id},
        {
            "$set": {
                "display_name": user.get('firstName', 'TestTrader') + " (Mock)",
                "is_public": True,
                "bio": "A passionate trader with some mock data.",
                "stats": {
                    "win_rate": 0.75,
                    "total_pnl": 12500.50,
                    "sharpe_ratio": 2.1,
                    "avg_ai_score": 0.85,
                    "total_signals": 42
                },
                "follower_count": 1337,
                "total_rewards_earned": 500.25
            }
        },
        upsert=True
    )
    
    # Add a mock trader to follow and copy from
    mock_trader_id = "mock_trader_" + str(uuid.uuid4())[:8]
    await st_db.trader_profiles.insert_one({
        "user_id": mock_trader_id,
        "display_name": "AI Quant Master",
        "is_public": True,
        "bio": "Algo trading 24/7",
        "stats": {
            "win_rate": 0.95,
            "total_pnl": 45000.00,
            "sharpe_ratio": 3.4,
            "avg_ai_score": 0.92,
            "total_signals": 120
        },
        "follower_count": 5000,
        "total_rewards_earned": 2500.00
    })

    # Follow the mock trader
    await st_db.follow_relations.update_one(
        {"follower_id": user_id, "trader_id": mock_trader_id},
        {"$set": {"copy_enabled": True, "copy_settings": {"max_trade_size": 1000, "min_ai_score": 0.7, "symbols_filter": []}, "created_at": datetime.now(timezone.utc)}},
        upsert=True
    )

    # Add mock Copy History (user copied someone)
    for i in range(5):
        is_open = i == 0
        pnl = random.uniform(-50, 150) if not is_open else 0.0
        await st_db.copy_trades.insert_one({
            "copy_id": "copy_" + str(uuid.uuid4()),
            "signal_id": "sig_" + str(uuid.uuid4()),
            "follower_id": user_id,
            "trader_id": mock_trader_id,
            "symbol": random.choice(["BTC/USDT", "ETH/USDT", "SOL/USDT", "HBAR/USDT"]),
            "direction": random.choice(["long", "short"]),
            "amount": random.choice([100.0, 500.0, 1000.0]),
            "entry_price": random.uniform(10, 50000),
            "exit_price": 0.0 if is_open else random.uniform(10, 50000),
            "pnl": pnl,
            "pctt_fee_total": max(0.0, pnl * 0.1) if not is_open else 0.0,
            "pctt_fee_platform": max(0.0, pnl * 0.07) if not is_open else 0.0,
            "pctt_fee_publisher": max(0.0, pnl * 0.03) if not is_open else 0.0,
            "status": "open" if is_open else "closed",
            "executed_at": datetime.now(timezone.utc) - timedelta(days=i),
            "closed_at": None if is_open else datetime.now(timezone.utc) - timedelta(days=i) + timedelta(hours=random.randint(1, 24))
        })

    # Add mock Publisher Rewards (someone copied the user)
    for i in range(3):
        pnl = random.uniform(10, 300)
        await st_db.copy_trades.insert_one({
            "copy_id": "copy_" + str(uuid.uuid4()),
            "signal_id": "sig_" + str(uuid.uuid4()),
            "follower_id": "random_follower_" + str(uuid.uuid4())[:8],
            "trader_id": user_id,
            "symbol": random.choice(["DOGE/USDT", "XRP/USDT"]),
            "direction": "long",
            "amount": 2000.0,
            "entry_price": 100.0,
            "exit_price": 110.0,
            "pnl": pnl,
            "pctt_fee_total": pnl * 0.1,
            "pctt_fee_platform": pnl * 0.07,
            "pctt_fee_publisher": pnl * 0.03,
            "status": "closed",
            "executed_at": datetime.now(timezone.utc) - timedelta(days=i+2),
            "closed_at": datetime.now(timezone.utc) - timedelta(days=i+1)
        })

    print("Mock data inserted successfully! Please refresh the page.")

if __name__ == "__main__":
    asyncio.run(seed_data())
