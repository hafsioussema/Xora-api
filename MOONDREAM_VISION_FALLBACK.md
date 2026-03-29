# 3-Tier Vision Analysis Fallback System (Moondream + Gemini)

## Overview

The vision analysis system implements a 3-tier fallback strategy for image-to-workflow analysis:

```
User uploads Screenshot/Sketch
         ↓
┌─────────────────────────────────┐
│ TIER 1: Gemini 2.5 Flash        │ (Primary - Premium quality)
│ Status: Try first               │ Quota-limited (20 requests/day free)
│ Fallback: On 429 quota error    │ Returns structured analysis
└─────────────────────────────────┘
         ↓ (On failure)
┌─────────────────────────────────┐
│ TIER 2: Moondream 2B Docker     │ (Free Fallback - Always available)
│ Status: Auto-try on Gemini fail │ Unlimited requests
│ Fallback: On connection error   │ ~5-8s latency per request
└─────────────────────────────────┘
         ↓ (On failure)
┌─────────────────────────────────┐
│ TIER 3: Degraded Mode           │ (Last Resort)
│ Status: Always available        │ Basic text extraction
│ Returns: Minimal workflow       │ ~1s latency
└─────────────────────────────────┘
         ↓
      Response to user with tier info
```

---

## Architecture

### Core Components

#### 1. **VisionAnalysisOrchestratorService** (`src/ai/services/vision-analysis-orchestrator.service.ts`)

Implements the 3-tier fallback logic:

```typescript
// Main entry point
async analyzeImageWithFallback(
  imageBase64: string,
  sourceType: 'screenshot' | 'sketch',
  userNotes?: string,
  mimeType?: string
): Promise<{
  analysis: WorkflowStructureAnalysis;
  tier: 'gemini' | 'moondream' | 'degraded';
  timestamp: number;
}>;
```

**Flow:**
1. Attempts Tier 1 (Gemini) → On success: returns result with `tier: 'gemini'`
2. On Gemini failure/quota: Attempts Tier 2 (Moondream)
3. On Moondream failure: Returns Tier 3 (Degraded)
4. All attempts logged with timestamps and error details

#### 2. **Moondream Docker Service** (`Dockerfile.moondream`, `moondream_server.py`)

FastAPI server running Moondream 2B model locally:

- **Port**: 8001
- **Endpoint**: `/analyze-workflow` (POST)
- **Model**: vikhyatk/moondream2 (2B parameters)
- **Memory**: 4-6GB RAM recommended
- **Latency**: 5-8 seconds per analysis

**API Endpoints:**
- `GET /health` - Health check
- `POST /analyze-image` - General image analysis
- `POST /analyze-workflow` - Specialized workflow analysis
- `GET /models` - List available models

#### 3. **Updated AIWorkflowController** (`src/ai/controllers/ai-workflow.controller.ts`)

Modified endpoints to use the orchestrator:

- `POST /ai/screenshot/analyze` - Now uses 3-tier fallback
- `POST /ai/sketch/analyze` - Now uses 3-tier fallback
- `GET /ai/vision/health` - Check Moondream status

Response now includes `analysisTier` field indicating which tier was used.

---

## Setup Instructions

### Prerequisites

- Docker & Docker Compose installed
- NestJS backend running (port 3001)
- 4-6GB free RAM for Moondream model

### Step 1: Start Moondream Docker Container

```bash
cd /path/to/PromptChain-api

# Start only Moondream (without other services)
docker-compose up moondream-vision

# OR start all services (n8n + nginx + moondream)
docker-compose up
```

**First run:** Model downloads (~2.5GB) - takes 2-5 minutes

Check if ready:
```bash
curl -s http://localhost:8001/health | jq .
```

Expected output:
```json
{
  "status": "healthy",
  "model_loaded": true,
  "device": "cuda:0" or "cpu"
}
```

### Step 2: Verify Configuration

Check `.env` file has Moondream settings:
```bash
MOONDREAM_ENDPOINT=http://localhost:8001
MOONDREAM_ENABLED=true
VISION_FALLBACK_STRATEGY=gemini-moondream-degraded
VISION_FALLBACK_LOG_LEVEL=debug
```

### Step 3: Start Backend

```bash
cd /path/to/PromptChain-api

# Install dependencies
npm install

# Build
npm run build

# Start with logging visible
npm run start:dev

# OR start production build
npm run start
```

### Step 4: Test Vision Analysis

```bash
# Upload a screenshot for analysis
curl -X POST http://localhost:3001/api/ai/screenshot/analyze \
  -F "file=@/path/to/screenshot.png" \
  -F "notes=This is a workflow diagram" \
  -H "Authorization: Bearer YOUR_JWT_TOKEN"
```

Response includes `analysisTier` field:
```json
{
  "analysis": { /* workflow structure */ },
  "analysisTier": "moondream",  // or "gemini" / "degraded"
  "workflow": { /* n8n workflow */ },
  "suggestedIntegrations": []
}
```

---

## Behavior & Logging

### All Attempts Logged

The system logs each tier attempt:

```
📸 Starting vision analysis for screenshot (user_notes: yes)
🔵 Tier 1: Attempting Gemini 2.5 Flash...
⚠️ [GEMINI] Quota exhausted (429) - falling back to Moondream
🟢 Tier 2: Attempting Moondream 2B Docker...
✅ [MOONDREAM] Analysis complete (7834ms, 5 steps)
```

### Error Handling

**Gemini Quota Error:**
```
⚠️ [GEMINI] Quota exhausted (429) - falling back to Moondream
```
→ Automatically attempts Tier 2

**Moondream Connection Error:**
```
⚠️ [MOONDREAM] Error: ECONNREFUSED - falling back to degraded mode
```
→ Automatically attempts Tier 3

**All Tiers Failed:**
```
🔴 [DEGRADED] All tiers failed: Connection refused
```
→ Returns error to user with retry instructions

### Confidence Mapping

| Gemini | Moondream | Degraded |
|--------|-----------|----------|
| high   | low       | low      |
| medium | low       | low      |
| low    | low       | low      |

Gemini returns high-confidence analysis; Moondream/degraded mode return lower confidence (marked as `'low'` in all cases).

---

## Environment Variables

```bash
# Moondream Configuration
MOONDREAM_ENDPOINT=http://localhost:8001
MOONDREAM_ENABLED=true
VISION_FALLBACK_STRATEGY=gemini-moondream-degraded
VISION_FALLBACK_LOG_LEVEL=debug

# Gemini (existing)
GOOGLE_GENERATIVE_AI_KEY=your_key_here
```

---

## Health Check Endpoint

```bash
curl -s http://localhost:3001/api/ai/vision/health | jq .
```

Response:
```json
{
  "status": "ok",
  "moondream": {
    "online": true,
    "status": "healthy",
    "model_loaded": true,
    "device": "cuda:0"
  },
  "timestamp": "2026-03-28T12:34:56.789Z"
}
```

---

## Performance Characteristics

| Tier | Latency | Cost | Availability | Quality | Notes |
|------|---------|------|--------------|---------|-------|
| Gemini | 2-3s | $$$ (quota) | Quota-limited | Highest | Premium, fallback on 429 |
| Moondream | 5-8s | Free | Always | High | Self-hosted, unlimited |
| Degraded | 1s | Free | Always | Low | Basic extraction only |

---

## Troubleshooting

### Moondream Won't Start

```bash
# Check Docker logs
docker logs moondream-vision

# Verify port 8001 is free
lsof -i :8001

# Check memory availability
docker stats moondream-vision
```

**Solution:** Ensure 4GB+ free RAM

### Always Falling Back to Moondream

Check Gemini quota:
```bash
curl -s "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key=YOUR_GEMINI_KEY" \
  -H "Content-Type: application/json" \
  -d '{"contents":[{"parts":[{"text":"test"}]}]}'
```

If 429 error → Gemini quota exhausted

### Backend Crashes on Vision Request

Check backend logs:
```bash
# If running with `npm run start:dev`
# Errors visible in terminal

# Verify Moondream is running
curl http://localhost:8001/health
```

---

## File Changes Summary

### New Files
- `Dockerfile.moondream` - Moondream Docker image
- `moondream_server.py` - FastAPI Moondream server
- `src/ai/services/vision-analysis-orchestrator.service.ts` - 3-tier orchestrator

### Modified Files
- `docker-compose.yml` - Added Moondream service
- `src/ai/controllers/ai-workflow.controller.ts` - Use orchestrator
- `src/ai/ai.module.ts` - Inject new service
- `.env` - Added Moondream config vars
- `.env.example` - Documented Moondream vars

### Backward Compatibility
✅ Existing code unchanged - orchestrator is injected transparently
✅ Response format extended (added `analysisTier` field)
✅ All existing endpoints still work

---

## Testing the Fallback Chain

### Simulate Gemini Quota Exhaustion

1. Keep Moondream running:
   ```bash
   docker-compose up moondream-vision
   ```

2. Stop/disable Gemini (or set invalid API key)

3. Upload screenshot - should fallback to Moondream:
   ```
   ⚠️ [GEMINI] Error: Invalid API key - attempting fallback
   🟢 Tier 2: Attempting Moondream 2B Docker...
   ✅ [MOONDREAM] Analysis complete (7834ms, 5 steps)
   ```

### Simulate All Tiers Failing

1. Stop Moondream:
   ```bash
   docker stop moondream-vision
   ```

2. Upload screenshot - should degrade:
   ```
   ⚠️ [GEMINI] Error: Invalid API key - attempting fallback
   ⚠️ [MOONDREAM] Error: ECONNREFUSED - falling back to degraded mode
   🟡 Tier 3: Using degraded analysis mode...
   ⚠️ [DEGRADED] Analysis complete (145ms, 1 steps)
   ```

---

## Next Steps

1. **Deploy Moondream to production**:
   - Use cloud GPU (AWS/Azure) for Tier 2
   - Or keep self-hosted in same VPC

2. **Monitor tier usage**:
   - Track which tier is used most
   - Monitor Gemini quota consumption
   - Alert if Moondream offline

3. **Optimize Moondream performance**:
   - Use 0.5B model if latency is critical
   - Add model quantization (4-bit)
   - Cache results for similar images

4. **Enhance degraded mode**:
   - Add OCR (Tesseract) to extract text
   - Improve service detection heuristics
   - Add user feedback to improve guesses

---

## Support & Issues

- **Moondream GitHub**: https://github.com/vikhyat/moondream
- **Gemini API Docs**: https://ai.google.dev/
- **Docker Logs**: `docker logs moondream-vision`
- **Backend Logs**: Check terminal output from `npm run start:dev`
