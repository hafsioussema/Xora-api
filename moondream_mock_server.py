"""
Mock Moondream Server for testing 3-tier fallback system
Simulates the Moondream vision analysis API without requiring model download
"""

from fastapi import FastAPI, File, UploadFile, HTTPException
from fastapi.responses import JSONResponse
import uvicorn
from typing import Optional
import json

app = FastAPI(title="Moondream Mock Server", version="0.1.0")

# Mock analysis responses
MOCK_RESPONSES = {
    "workflow_structure": {
        "steps": [
            {
                "description": "Send WhatsApp message",
                "services": ["WhatsApp", "Twilio"],
                "nodeType": "n8n-nodes-base.twilio",
                "confidence": "high"
            },
            {
                "description": "Save to database",
                "services": ["MongoDB"],
                "nodeType": "n8n-nodes-base.mongodb",
                "confidence": "medium"
            }
        ],
        "overallStructureConfidence": "high",
        "detectedServices": ["WhatsApp", "Twilio", "MongoDB"],
        "estimatedComplexity": "medium"
    }
}

@app.get("/health")
async def health():
    """Health check endpoint"""
    return {
        "status": "ok",
        "service": "moondream-mock",
        "version": "0.1.0",
        "model": "moondream-2b-mock"
    }

@app.post("/analyze-image")
async def analyze_image(file: UploadFile = File(...)):
    """
    Analyze image and return workflow structure
    Mock version - returns predefined response
    """
    try:
        # Read file to validate it exists
        content = await file.read()
        if len(content) == 0:
            raise HTTPException(status_code=400, detail="Empty file")
        
        # Return mock analysis
        return {
            "success": True,
            "analysis": MOCK_RESPONSES["workflow_structure"],
            "processing_time_ms": 2500,
            "model": "moondream-2b-mock",
            "input_size_bytes": len(content)
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/analyze-workflow")
async def analyze_workflow(file: UploadFile = File(...)):
    """
    Analyze workflow diagram and return structure
    Mock version - returns predefined response
    """
    try:
        content = await file.read()
        if len(content) == 0:
            raise HTTPException(status_code=400, detail="Empty file")
        
        return {
            "success": True,
            "analysis": MOCK_RESPONSES["workflow_structure"],
            "processing_time_ms": 2500,
            "model": "moondream-2b-mock"
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8001, log_level="info")
