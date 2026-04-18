import asyncio
import logging
import sys

from app.core.database import connect_to_mongo, close_mongo_connection, get_database
from app.services.ml_engine import MLEngineService
from app.services.orchestrators import PredictionOrchestrator
from app.services.data_collector import DataCollectorService
from app.services.feature_engineering import FeatureEngineeringService

# Setup basic logging to see the output
logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

async def test_ml():
    await connect_to_mongo()
    db = get_database()
    if db is None:
        print("Failed to connect to DB.")
        return

    symbol = "HBAR/USDT"
    timeframe = "1h"

    print(f"\n--- 1. Fetching Data for {symbol} ---")
    dc = DataCollectorService(db)
    await dc.collect_market_data(symbol, timeframe, limit=500)
    
    print(f"\n--- 2. Engineering Features ---")
    fe = FeatureEngineeringService(db)
    await fe.compute_features(symbol, timeframe)

    print(f"\n--- 3. Running ML Training Pipeline ---")
    ml = MLEngineService(db)
    try:
        # Train the models and see the results
        results = await ml.train(symbol, timeframe)
        print("\n--- Training Results ---")
        for res in results:
            if isinstance(res, dict):
                print(f"Model: {res.get('model_type')}")
                print(f"  F1 Score: {res.get('f1_score')}")
                print(f"  Accuracy: {res.get('accuracy')}")
                print(f"  Hyperparameters: {res.get('hyperparameters')}")
            else:
                print(str(res))
    except Exception as e:
        print(f"Training failed: {e}")

    print(f"\n--- 4. Testing Ensemble Prediction ---")
    pred_orch = PredictionOrchestrator(db)
    try:
        prediction = await pred_orch.predict(symbol, timeframe, model_type="ensemble")
        print("\n--- Final Prediction Result ---")
        print(f"Algorithm Selected: {prediction.get('prediction')}")
        print(f"Confidence: {prediction.get('confidence')}")
        print(f"Probabilities: {prediction.get('probabilities')}")
        print(f"Model Used: {prediction.get('model_metadata', {}).get('models_used')}")
    except Exception as e:
        print(f"Prediction failed: {e}")

    await close_mongo_connection()

if __name__ == "__main__":
    asyncio.run(test_ml())
