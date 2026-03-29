#!/usr/bin/env python3
"""Check MongoDB collections and data."""
import pymongo
import json
from datetime import datetime
from app.config import settings

client = pymongo.MongoClient(settings.mongo_uri)
db = client[settings.mongo_db_name]

print("=" * 60)
print("MongoDB Data Check")
print("=" * 60)

collections = ["market_data", "predictions", "features", "model_versions"]

for coll_name in collections:
    count = db[coll_name].count_documents({})
    print(f"\n{coll_name}: {count} documents")
    
    if count > 0:
        # Get one document
        doc = db[coll_name].find_one(sort=[("timestamp", -1)])
        if doc:
            # Remove _id for cleaner output
            doc_clean = {k: v for k, v in doc.items() if k != "_id"}
            print(f"  Latest doc sample: {list(doc_clean.keys())[:5]}...")

print("\n" + "=" * 60)
print("Detailed Check: Predictions")
print("=" * 60)

preds = list(db.predictions.find().sort("timestamp", -1).limit(2))
if preds:
    for p in preds:
        print(f"\nPrediction:")
        print(f"  Symbol: {p.get('symbol')}")
        print(f"  Timeframe: {p.get('timeframe')}")
        print(f"  Prediction: {p.get('prediction')}")
        print(f"  Confidence: {p.get('confidence')}")
        print(f"  Timestamp: {p.get('timestamp')}")
else:
    print("NO PREDICTIONS FOUND!")

print("\n" + "=" * 60)
print("Detailed Check: Market Data")
print("=" * 60)

candles = list(db.market_data.find({"symbol": "HBAR/USDT", "timeframe": "1h"}).sort("timestamp", -1).limit(3))
if candles:
    print(f"\nFound {len(candles)} candles for HBAR/USDT 1h")
    c = candles[0]
    print(f"  Latest: timestamp={c.get('timestamp')}, open={c.get('open')}, close={c.get('close')}")
else:
    print("NO CANDLES FOUND!")

client.close()
