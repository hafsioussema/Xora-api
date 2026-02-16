
import requests
import time

BASE_URL = "http://localhost:8001/api/v1"
SYMBOL = "HBAR/USDT"
TIMEFRAME = "1h"

def run_step(name, method, endpoint, params=None, json=None):
    print(f"⏳ {name}...", end=" ", flush=True)
    try:
        if method == "GET":
            resp = requests.get(f"{BASE_URL}{endpoint}", params=params)
        elif method == "POST":
            resp = requests.post(f"{BASE_URL}{endpoint}", params=params, json=json)
        
        if resp.status_code >= 400:
            print(f"❌ Failed ({resp.status_code}): {resp.text}")
            return False
        print("✅ Done")
        return True
    except Exception as e:
        print(f"❌ Error: {e}")
        return False

def main():
    print(f"🚀 Seeding AI Trading Assistant for {SYMBOL}...")
    
    # 1. Collect Data
    if not run_step("Collecting Market Data", "POST", "/data/collect/market", 
                   params={"symbol": SYMBOL, "timeframe": TIMEFRAME, "limit": 500}):
        return

    # 2. Compute Features
    if not run_step("Computing Features", "POST", "/features/compute",
                   params={"symbol": SYMBOL, "timeframe": TIMEFRAME, "lookback": 500, "force": True}):
        return

    # 3. Train Models
    if not run_step("Training ML Model", "POST", "/ml/train", 
                   json={
                       "symbol": SYMBOL, 
                       "timeframe": TIMEFRAME,
                       "model_types": ["xgboost", "lightgbm"],
                       "test_size": 0.2
                   }):
        return

    # 4. Generate Prediction
    if not run_step("Generating Prediction", "POST", "/ml/predict", 
                   json={
                       "symbol": SYMBOL, 
                       "timeframe": TIMEFRAME,
                       "model_type": "xgboost"
                   }):
        return

    # 5. Evaluate Risk
    if not run_step("Evaluating Risk", "POST", "/risk/evaluate", 
                   json={
                       "symbol": SYMBOL, 
                       "timeframe": TIMEFRAME,
                       "portfolio_value": 10000
                   }):
        return

    # 6. Generate Explanation
    if not run_step("Generating Explanation", "POST", "/explain/generate", 
                   json={
                       "symbol": SYMBOL, 
                       "timeframe": TIMEFRAME,
                       "use_shap": True
                   }):
        pass

    print("\n✨ Pipeline complete! Refresh the UI.")

if __name__ == "__main__":
    main()
