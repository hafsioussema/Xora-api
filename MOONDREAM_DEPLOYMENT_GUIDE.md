# Moondream Deployment Guide & Troubleshooting

## Overview

Moondream 2B is a 2-billion parameter vision language model used as Tier 2 (free fallback) in the 3-tier vision analysis system when Gemini quota is exhausted.

## Quick Start (Development/Testing)

### Use Mock Server (Recommended for local development)

```bash
# Build the mock server (runs in seconds, no model download)
docker build -f Dockerfile.moondream.mock -t moondream-vision-mock:latest .

# Start mock server
docker run -p 8001:8001 moondream-vision-mock:latest

# Backend will automatically use mock at http://localhost:8001
```

### Use Real Moondream (Production)

```bash
docker build -f Dockerfile.moondream -t moondream-vision:latest .
docker run -p 8001:8001 moondream-vision:latest
```

## Known Issues

### NumPy Compatibility (ARM64 / macOS)

**Problem:** When building on macOS or ARM64 systems, you may see:
```
UserWarning: Failed to initialize NumPy: 
A module that was compiled using NumPy 1.x cannot be run in
NumPy 2.4.3 as it may crash...
```

**Root Cause:** 
- PyTorch 2.1.2 wheels for ARM64 were built against NumPy 1.x
- torchvision==0.16.2 dependencies allow numpy>=0, so pip resolver chooses numpy 2.x
- The combination is incompatible

**Solutions (in order of preference):**

#### Solution 1: Use Mock Server (Fastest)
Use `Dockerfile.moondream.mock` for testing. It's fully functional for testing the 3-tier fallback system and builds in ~5-10 seconds with zero model downloads.

#### Solution 2: Use Cloud GPU Deployment (Production)
Deploy to cloud providers with GPU support:
- **AWS**: SageMaker, EC2 with GPU
- **Azure**: ML Services with GPU
- **Google Cloud**: VertexAI with GPU
- **HuggingFace**: Inference API

These environments have pre-configured Python stacks that work correctly.

#### Solution 3: Use x86_64 Docker
If deploying to x86_64 systems (Linux servers, AWS EC2), the Dockerfile works correctly:
```bash
# Build for x86_64 (on Linux server or with buildx)
docker build -f Dockerfile.moondream -t moondream-vision:latest .
```

#### Solution 4: Use Conda (Local Development)
Conda better handles binary compatibility:
```bash
conda create -n moondream python=3.11
conda activate moondream
conda install pytorch torchvision torchaudio -c pytorch
conda install -c conda-forge numpy=1.26
conda install transformers moondream fastapi uvicorn
python moondream_server.py
```

#### Solution 5: Upgrade PyTorch (Experimental)
Try newer PyTorch versions (2.2+) which may have better arm64 wheels:
```bash
# Update Dockerfile torch versions to:
torch==2.2.0
torchvision==0.17.0
torchaudio==2.2.0
```

## Architecture

### 3-Tier Vision Analysis System

```
User Image
    ↓
Tier 1: Gemini 2.5 Flash (Premium, quota-limited)
    ├─ Quality: Highest
    ├─ Cost: High
    ├─ Quota: 20 requests/day free
    └─ Error → Fallback
         ↓
Tier 2: Moondream 2B (Free, unlimited)  ← This service
    ├─ Quality: High  
    ├─ Cost: Free
    ├─ Speed: ~5-8s per image
    └─ Error → Fallback
         ↓
Tier 3: Degraded Text Extraction
    ├─ Quality: Low
    ├─ Cost: Free
    └─ Speed: <100ms
```

### Moondream Endpoints

- `GET /health` - Server health check
- `POST /analyze-image` - General image analysis
- `POST /analyze-workflow` - Workflow-specific analysis (returns Gemini-compatible format)
- `GET /models` - List available models

## Response Format

### `/analyze-workflow` Response
```json
{
  "mode": "workflow_analysis",
  "tier": "moondream",
  "analysis": {
    "summary": "Workflow description",
    "workflow_steps": "Step 1: ...\nStep 2: ...",
    "connections": "Connection between steps...",
    "services": "Detected services..."
  }
}
```

This format is mapped by `VisionAnalysisOrchestratorService` to match Gemini's output format.

## Performance Characteristics

| Aspect | Value |
|--------|-------|
| Model Size | 2 billion parameters |
| Load Time | 15-25 minutes (first build) |
| Inference Time | 5-8 seconds per image |
| Memory Usage | 4-6GB RAM recommended |
| GPU Memory | Optional, falls back to CPU (slow) |
| Max Image Size | ~5MP recommended |

## Environment Variables

- `HF_HOME=/models` - Hugging Face cache directory for model weights
- `MOONDREAM_MODEL_SIZE=2b` - Model variant (2b or 5b)
- `PORT=8001` - Server port (default)
- `HOST=0.0.0.0` - Server host (default)

## Testing

### Test Mock Server
```bash
curl -X POST http://localhost:8001/analyze-workflow \
  -F "file=@test_screenshot.png"
```

### Test Backend Integration
```bash
# Start backend
cd PromptChain-api
npm start

# Call vision analysis endpoint
curl -X POST http://localhost:3000/api/ai/screenshot/analyze \
  -F "file=@test_screenshot.png"

# Check response includes "analysisTier": "moondream"
```

### Test Error Handling
```bash
# Kill Moondream container to test Tier 3 fallback
# Endpoint should still work with degraded mode
```

## Production Checklist

- [ ] Use cloud GPU deployment or x86_64 Linux
- [ ] Test with real workflow images
- [ ] Monitor inference times
- [ ] Set up model caching strategy
- [ ] Configure resource limits (memory, CPU)
- [ ] Add logging/monitoring for analysis tiers
- [ ] Document fallback behavior for stakeholders
- [ ] Test complete error chain (Tier 1 → 2 → 3)

## Migration Path

1. **Phase 1 (Current)**: Mock server for development/testing
2. **Phase 2**: Deploy real Moondream to cloud GPU (AWS SageMaker, Azure ML, etc.)
3. **Phase 3**: Optional - Fine-tune Moondream on workflow samples for higher accuracy
4. **Phase 4**: Optional - Use Mixture-of-Experts or ensemble with other vision models

## References

- Moondream Model: https://github.com/vikhyatk/moondream
- PyTorch NumPy Issue: https://pytorch.org/get-started/locally/
- Hugging Face Model Card: https://huggingface.co/vikhyatk/moondream2

## Support

For issues:
1. Check if `analysisTier: "degraded"` in response (means Moondream failed)
2. Review server logs: `docker logs <container_id>`
3. Try mock server to isolate the issue
4. For NumPy issues on ARM64, use mock server or cloud deployment
