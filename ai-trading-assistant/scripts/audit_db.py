
import asyncio
from motor.motor_asyncio import AsyncIOMotorClient

MONGO_URI = "mongodb://localhost:27017"
DB_NAME = "ai_trading_assistant"

async def audit_db():
    client = AsyncIOMotorClient(MONGO_URI)
    db = client[DB_NAME]
    
    collections = ["market_data", "predictions", "risk_signals", "explanations", "backtests", "features"]
    
    print(f"--- MongoDB Audit: {DB_NAME} ---")
    for col in collections:
        count = await db[col].count_documents({})
        print(f"Collection '{col}': {count} documents")
        if count > 0:
            doc = await db[col].find_one()
            print(f"  Sample {col}: {list(doc.keys())}")
            
    client.close()

if __name__ == "__main__":
    asyncio.run(audit_db())
