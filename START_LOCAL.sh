#!/bin/bash

# Quick Start Script for PromptChain Backend with 3-Tier Vision Fallback
# Usage: ./START_LOCAL.sh

set -e

echo "🚀 PromptChain Backend Quick Start"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo ""

# Colors
GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m' # No Color

# Step 1: Verify Docker
echo -e "${BLUE}1️⃣  Checking Docker...${NC}"
if ! command -v docker &> /dev/null; then
    echo -e "${RED}❌ Docker not found. Please install Docker.${NC}"
    exit 1
fi
echo -e "${GREEN}✅ Docker found${NC}"

# Step 2: Start Moondream
echo ""
echo -e "${BLUE}2️⃣  Starting Moondream 2B Docker container...${NC}"
docker-compose up -d moondream-vision
echo -e "${YELLOW}⏳ Waiting for Moondream to load (this takes 1-2 minutes on first run)...${NC}"

# Wait for Moondream to be ready
max_attempts=60
attempt=0
while [ $attempt -lt $max_attempts ]; do
    if curl -s http://localhost:8001/health | grep -q "healthy"; then
        echo -e "${GREEN}✅ Moondream is ready!${NC}"
        break
    fi
    echo -n "."
    sleep 2
    attempt=$((attempt + 1))
done

if [ $attempt -eq $max_attempts ]; then
    echo ""
    echo -e "${YELLOW}⚠️  Moondream is still loading (check docker logs: docker logs moondream-vision)${NC}"
fi

# Step 3: Install dependencies
echo ""
echo -e "${BLUE}3️⃣  Installing NestJS dependencies...${NC}"
npm install
echo -e "${GREEN}✅ Dependencies installed${NC}"

# Step 4: Build
echo ""
echo -e "${BLUE}4️⃣  Building NestJS backend...${NC}"
npm run build
echo -e "${GREEN}✅ Build successful${NC}"

# Step 5: Start Backend
echo ""
echo -e "${BLUE}5️⃣  Starting NestJS backend on port 3001...${NC}"
echo ""
echo -e "${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${GREEN}✅ All systems ready!${NC}"
echo ""
echo "📋 Status:"
echo "   Backend: http://localhost:3001"
echo "   Moondream: http://localhost:8001/health"
echo "   n8n: http://localhost:5678 (if running)"
echo ""
echo "🔍 Vision Analysis Tiers:"
echo "   Tier 1: Gemini 2.5 Flash (primary)"
echo "   Tier 2: Moondream 2B (fallback, now running)"
echo "   Tier 3: Degraded mode (last resort)"
echo ""
echo "📚 Documentation: MOONDREAM_VISION_FALLBACK.md"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo ""

npm run start:dev
