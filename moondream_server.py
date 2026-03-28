"""
Moondream 2B Vision Model FastAPI Server
Provides REST API endpoints for image analysis
"""

import os
import io
import base64
import logging
from typing import Optional
from enum import Enum

import torch
from PIL import Image
from transformers import AutoTokenizer

# Handle different moondream import paths (version compatibility)
try:
    from moondream.hf import LATEST_REVISION, Moondream, detect_device
except ImportError:
    try:
        # Fallback for newer moondream versions
        from moondream import Moondream, detect_device, LATEST_REVISION
    except ImportError:
        # Fallback for moondream as direct module
        from moondream import Moondream, detect_device
        LATEST_REVISION = "2024-03-21"  # Default if not available

from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.responses import JSONResponse
import uvicorn

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Moondream Vision API",
    description="Vision analysis powered by Moondream 2B",
    version="1.0.0"
)

# Global model state
class ModelState:
    model = None
    tokenizer = None
    device = None
    dtype = None

state = ModelState()

class AnalysisMode(str, Enum):
    QUERY = "query"
    CAPTION = "caption"
    DETECT = "detect"

@app.on_event("startup")
async def load_model():
    """Load Moondream model on startup"""
    logger.info("Loading Moondream 2B model...")
    try:
        # Detect device
        device, dtype = detect_device()
        if device != torch.device("cpu"):
            logger.info(f"Using device: {device}")
        else:
            logger.warning("Using CPU - inference will be slow. GPU recommended.")
        
        state.device = device
        state.dtype = dtype
        
        # Load tokenizer
        model_id = "vikhyatk/moondream2"
        state.tokenizer = AutoTokenizer.from_pretrained(
            model_id,
            revision=LATEST_REVISION
        )
        
        # Load model
        state.model = Moondream.from_pretrained(
            model_id,
            revision=LATEST_REVISION,
            torch_dtype=dtype,
        ).to(device=device)
        state.model.eval()
        
        logger.info("Moondream 2B model loaded successfully")
    except Exception as e:
        logger.error(f"Failed to load model: {e}", exc_info=True)
        raise

@app.get("/health")
async def health_check():
    """Health check endpoint"""
    return {
        "status": "healthy",
        "model_loaded": state.model is not None,
        "device": str(state.device)
    }

@app.post("/analyze-image")
async def analyze_image(
    file: UploadFile = File(...),
    mode: AnalysisMode = AnalysisMode.QUERY,
    query: Optional[str] = None
):
    """
    Analyze image and return structured workflow analysis
    
    Args:
        file: Image file (JPEG, PNG)
        mode: Analysis mode (query, caption, detect)
        query: Optional query for VQA mode
    
    Returns:
        JSON with analysis results
    """
    try:
        if state.model is None:
            raise HTTPException(status_code=503, detail="Model not loaded")
        
        # Read and validate image
        contents = await file.read()
        if not contents:
            raise HTTPException(status_code=400, detail="Empty file")
        
        image = Image.open(io.BytesIO(contents))
        if image.mode not in ['RGB', 'RGBA', 'L']:
            image = image.convert('RGB')
        
        logger.info(f"Processing image: {file.filename} (mode={mode})")
        
        # Analyze based on mode
        with torch.no_grad():
            image_embeds = state.model.encode_image(image)
            
            if mode == AnalysisMode.QUERY:
                if not query:
                    query = "Describe this image in detail, focusing on any UI elements, workflow steps, or automation patterns visible."
                
                result = state.model.query(
                    image_embeds=image_embeds,
                    tokenizer=state.tokenizer,
                    question=query
                )
                return {
                    "mode": "query",
                    "query": query,
                    "response": result,
                    "tier": "moondream"
                }
            
            elif mode == AnalysisMode.CAPTION:
                result = state.model.caption(
                    image_embeds=image_embeds,
                    tokenizer=state.tokenizer
                )
                return {
                    "mode": "caption",
                    "caption": result,
                    "tier": "moondream"
                }
            
            elif mode == AnalysisMode.DETECT:
                # For workflow detection, we use VQA
                query = "What are the main steps or components visible in this workflow diagram? List them as numbered steps."
                result = state.model.query(
                    image_embeds=image_embeds,
                    tokenizer=state.tokenizer,
                    question=query
                )
                return {
                    "mode": "detect",
                    "detection": result,
                    "tier": "moondream"
                }
    
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Analysis error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/analyze-workflow")
async def analyze_workflow(file: UploadFile = File(...)):
    """
    Specialized endpoint for workflow analysis
    Returns structured workflow data matching Gemini format
    """
    try:
        if state.model is None:
            raise HTTPException(status_code=503, detail="Model not loaded")
        
        contents = await file.read()
        if not contents:
            raise HTTPException(status_code=400, detail="Empty file")
        
        image = Image.open(io.BytesIO(contents))
        if image.mode not in ['RGB', 'RGBA', 'L']:
            image = image.convert('RGB')
        
        logger.info(f"Analyzing workflow image: {file.filename}")
        
        # Multi-step analysis for workflow understanding
        with torch.no_grad():
            image_embeds = state.model.encode_image(image)
            
            # Step 1: Get caption
            caption = state.model.caption(
                image_embeds=image_embeds,
                tokenizer=state.tokenizer
            )
            
            # Step 2: Detect workflow steps
            steps_query = "List all the workflow steps, nodes, or triggers visible in this image. For each step, describe its purpose and any labels or text visible."
            steps_response = state.model.query(
                image_embeds=image_embeds,
                tokenizer=state.tokenizer,
                question=steps_query
            )
            
            # Step 3: Detect connections/triggers
            triggers_query = "What are the connections between steps? What events or conditions trigger transitions between steps?"
            triggers_response = state.model.query(
                image_embeds=image_embeds,
                tokenizer=state.tokenizer,
                question=triggers_query
            )
            
            # Step 4: Detect integrations/services
            services_query = "What external services, APIs, or integrations are mentioned or implied in this workflow?"
            services_response = state.model.query(
                image_embeds=image_embeds,
                tokenizer=state.tokenizer,
                question=services_query
            )
        
        # Format response to match Gemini structure
        return {
            "mode": "workflow_analysis",
            "tier": "moondream",
            "analysis": {
                "summary": caption,
                "workflow_steps": steps_response,
                "connections": triggers_response,
                "services": services_response
            }
        }
    
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Workflow analysis error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/models")
async def list_models():
    """List available models and their specs"""
    return {
        "models": [
            {
                "id": "moondream-2b",
                "name": "Moondream 2B",
                "parameters": "2 billion",
                "type": "Vision Language Model",
                "capabilities": ["caption", "query", "detect"]
            }
        ],
        "loaded": state.model is not None,
        "device": str(state.device),
        "dtype": str(state.dtype)
    }

if __name__ == "__main__":
    port = int(os.getenv("PORT", 8001))
    host = os.getenv("HOST", "0.0.0.0")
    
    logger.info(f"Starting Moondream Vision API on {host}:{port}")
    uvicorn.run(app, host=host, port=port, log_level="info")
