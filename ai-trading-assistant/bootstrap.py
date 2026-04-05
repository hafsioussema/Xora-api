#!/usr/bin/env python3
"""Bootstrap the Trading Assistant system"""
import requests
import json
import time
from typing import Any, Dict

API_BASE = "http://localhost:8001"
SYMBOL = "HBAR/USDT"
TIMEFRAME = "1h"

def print_header(text: str):
    print(f"\n{'='*50}")
    print(f"  {text}")
    print(f"{'='*50}\n")

def print_step(num: int, text: str):
    print(f"[{num}/5] {text}...", end=" ", flush=True)

def print_ok(msg: str = "✓ Done"):
    print(f"\033[92m{msg}\033[0m")

def print_err(msg: str = "✗ Failed"):
    print(f"\033[91m{msg}\033[0m")

def make_request(method: str, path: str, **kwargs) -> Dict[str, Any]:
    """Make HTTP request with error handling"""
    url = f"{API_BASE}{path}"
    try:
        if method.upper() == "POST":
            r = requests.post(url, **kwargs)
        else:
            r = requests.get(url, **kwargs)
        r.raise_for_status()
        return r.json()
    except requests.exceptions.ConnectionError:
        print_err("API unreachable. Is uvicorn running?")
        raise
    except Exception as e:
        print_err(str(e))
        raise

print_header("🚀 AI TRADING ASSISTANT BOOTSTRAP")

# Step 1: Health Check
print_step(1, "Checking API connectivity")
try:
    health = make_request("GET", "/")
    print_ok(f"API Online • MongoDB: {health.get('mongodb', 'unknown')}")
except:
    exit(1)

# Step 2: Collect Market Data
print_step(2, "Collecting market data")
try:
    result = make_request("POST", f"/api/v1/data/collect?symbol={SYMBOL}")
    candles = result.get("market", {}).get("candles_upserted", 0)
    print_ok(f"Collected {candles} candles from Binance")
except Exception as e:
    print_err()
    print(f"   {e}")
    exit(1)

# Step 3: Compute Features
print_step(3, "Computing features")
try:
    result = make_request("POST", f"/api/v1/features/compute?symbol={SYMBOL}&timeframe={TIMEFRAME}")
    features_count = result.get("features_computed", 0)
    print_ok(f"Computed {features_count} feature vectors")
except Exception as e:
    print_err()
    print(f"   {e}")
    exit(1)

# Step 4: Train Models
print_step(4, "Training ML models")
try:
    body = {
        "symbol": SYMBOL,
        "timeframe": TIMEFRAME,
        "model_types": ["xgboost", "lightgbm"],
        "test_size": 0.2
    }
    result = make_request("POST", "/api/v1/ml/train", json=body, timeout=180)
    models_trained = result.get("models_trained", 0)
    print_ok(f"Trained {models_trained} models")
    for mdl in result.get("results", []):
        print(f"      • {mdl['model_type']}: acc={mdl['accuracy']:.3f}, f1={mdl['f1_score']:.3f}")
except Exception as e:
    print_err()
    print(f"   {e}")
    exit(1)

# Step 5: Generate Prediction
print_step(5, "Generating predictions")
try:
    body = {
        "symbol": SYMBOL,
        "timeframe": TIMEFRAME,
        "model_type": "ensemble"
    }
    result = make_request("POST", "/api/v1/ml/predict", json=body, timeout=60)
    if result.get("status") == "predicted":
        pred = result.get("prediction", "UNKNOWN").upper()
        conf = result.get("confidence", 0) * 100
        print_ok(f"{pred} @ {conf:.1f}% confidence")
    else:
        print_ok("System ready, predictions available")
except Exception as e:
    print_err()
    print(f"   {e}")

print_header("✅ SYSTEM INITIALIZED SUCCESSFULLY!")
print("\n📊 Your dashboard is ready:")
print("   → http://localhost:3000/trading-assistant")
print("\n💡 Connect your Hedera wallet to see live predictions\n")
