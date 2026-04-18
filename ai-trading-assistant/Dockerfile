# ── Base image: Python 3.12 slim ──
FROM python:3.12-slim

# ── System dependencies for ML libs (numpy, scikit-learn, xgboost, etc.) ──
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

# ── Working directory inside the container ──
WORKDIR /app

# ── Install Python dependencies first (cached layer) ──
# Upgrade pip first (old pip handles flaky networks poorly)
RUN pip install --upgrade pip

# Install CPU-only PyTorch first (much smaller, avoids GPU bloat)
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu

COPY requirements.txt .
RUN pip install --no-cache-dir --retries 5 --timeout 120 -r requirements.txt

# ── Copy application code ──
COPY . .

# ── Expose the port your app uses ──
EXPOSE 8001

# ── Container health check ──
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD curl -f http://localhost:8001/health || exit 1

# ── Start FastAPI on port 8001 ──
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8001"]

