import asyncio
from app.core.database import connect_to_mongo, close_mongo_connection, get_database
from app.services.ml_engine import MLEngineService
from app.services.orchestrators import PredictionOrchestrator
import logging

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

async def test_ml():
    await connect_to_mongo()
    db = get_database()
    
    # Clean up old corrupted models
    await db["model_versions"].delete_many({})
    print("Purged old model schemas.")

    symbol = "HBAR/USDT"
    timeframe = "1h"

    print(f"\n--- 1. Running ML Training Pipeline ---")
    ml = MLEngineService(db)
    try:
        results = await ml.train(symbol, timeframe)
        print("\n--- Training Results ---")
        for res in results:
            print(f"Model: {res.get('model_type')}")
            print(f"  Accuracy: {res.get('accuracy')}")
            print(f"  F1 Score: {res.get('f1_score')}")
            print(f"  Hyperparams: {res.get('hyperparameters')}")
    except Exception as e:
        print(f"Training failed: {e}")

    print(f"\n--- 2. Testing Ensemble Prediction ---")
    pred_orch = PredictionOrchestrator(db)
    try:
        prediction = await pred_orch.predict(symbol, timeframe, model_type="ensemble")
        print("\n--- Final Prediction Result ---")
        print(prediction)
    except Exception as e:
        print(f"Prediction failed: {e}")

    await close_mongo_connection()

if __name__ == "__main__":
    asyncio.run(test_ml())
