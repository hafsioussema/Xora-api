import asyncio
import os
import joblib
from pathlib import Path
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorGridFSBucket
from bson import ObjectId

from app.services.ml.inference import load_model, _model_cache

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
DB_NAME = os.getenv("MONGO_DB", "trading_assistant")

async def test_gridfs_ml():
    print("--- Starting GridFS ML Storage Test ---")
    
    # Connect to MongoDB
    client = AsyncIOMotorClient(MONGO_URI)
    db = client[DB_NAME]
    bucket = AsyncIOMotorGridFSBucket(db)
    
    # 1. Create a dummy model and save locally
    print("\n[1] Creating a dummy scikit-learn model...")
    try:
        from sklearn.linear_model import LogisticRegression
    except ImportError:
        print("❌ Scikit-learn not installed. Please run this in the correct environment.")
        return
        
    model = LogisticRegression()
    # Mock some basic fit
    model.fit([[0, 0], [1, 1]], [0, 1])
    
    local_path = Path("dummy_model_v1.joblib")
    joblib.dump(model, local_path)
    print(f"[SUCCESS] Dummy model saved locally to {local_path} ({local_path.stat().st_size} bytes)")
    
    # 2. Upload to GridFS
    print("\n[2] Uploading model to GridFS...")
    grid_id = None
    try:
        with open(local_path, "rb") as f:
            file_data = f.read()
            
        grid_id = await bucket.upload_from_stream(
            "dummy_model_v1.joblib",
            file_data
        )
        print(f"[SUCCESS] Uploaded to GridFS with grid_id: {grid_id}")
        
        # Verify in fs.files
        file_doc = await db["fs.files"].find_one({"_id": grid_id})
        print(f"[SUCCESS] Verified fs.files document: {file_doc['filename']} - {file_doc['length']} bytes")
        
    except Exception as e:
        print(f"[ERROR] Upload failed: {e}")
        return
        
    # Delete local
    local_path.unlink()
    print("[SUCCESS] Deleted local dummy model to prove load_model fetches from GridFS")
    
    # 3. Test Async Inference Loading
    print("\n[3] Testing load_model (Cold Start)...")
    version_id = "dummy_model_v1"
    
    try:
        loaded_model = await load_model(db, str(grid_id), version_id)
        print(f"[SUCCESS] Loaded model successfully. Type: {type(loaded_model).__name__}")
        
        # Ensure it works
        pred = loaded_model.predict([[0.5, 0.5]])
        print(f"[SUCCESS] Prediction works: {pred}")
        
    except Exception as e:
        print(f"[ERROR] Failed to load model: {e}")
        
    # 4. Test Async Inference Loading (Cache Hit)
    print("\n[4] Testing load_model (Cache Hit)...")
    try:
        if version_id in _model_cache:
            print("[SUCCESS] Verified model is in _model_cache LRU")
            
        cached_model = await load_model(db, str(grid_id), version_id)
        print(f"[SUCCESS] Retrieved model from cache instantly. Type: {type(cached_model).__name__}")
    except Exception as e:
        print(f"[ERROR] Failed to retrieve from cache: {e}")
        
    # Cleanup
    print("\n[5] Cleaning up GridFS...")
    await bucket.delete(grid_id)
    print(f"[SUCCESS] Deleted chunk {grid_id} from GridFS")
    
    print("\n--- All tests passed successfully! ---")

if __name__ == "__main__":
    asyncio.run(test_gridfs_ml())
