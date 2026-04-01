# Trading Assistant Bootstrap Script
$API_BASE = "http://localhost:8001"
$SYMBOL = "HBAR/USDT"
$TIMEFRAME = "1h"

Write-Host "🚀 AI Trading Assistant Bootstrap" -ForegroundColor Cyan
Write-Host "=====================================" -ForegroundColor Cyan
Write-Host ""

# Step 1: Health Check
Write-Host "[1/5] Checking API connectivity..." -ForegroundColor Yellow
try {
    $health = Invoke-RestMethod -Uri "$API_BASE/" -Method Get -TimeoutSec 5 -ErrorAction Stop
    Write-Host "✓ API is running!" -ForegroundColor Green
    Write-Host "  MongoDB: $($health.mongodb)" -ForegroundColor Green
} catch {
    Write-Host "✗ API is NOT running at $API_BASE" -ForegroundColor Red
    Write-Host "  Ensure FastAPI is started" -ForegroundColor Red
    exit 1
}

Write-Host ""
Write-Host "[2/5] Collecting market data from Binance..." -ForegroundColor Yellow
try {
    $result = Invoke-RestMethod -Uri "$API_BASE/api/v1/data/collect?symbol=$SYMBOL" -Method Post -TimeoutSec 60 -ErrorAction Stop
    $candles = $result.market.candles_upserted
    Write-Host "✓ Collected $candles candles" -ForegroundColor Green
} catch {
    Write-Host "✗ Data collection failed: $_" -ForegroundColor Red
    exit 1
}

Write-Host ""
Write-Host "[3/5] Computing features..." -ForegroundColor Yellow
try {
    $result = Invoke-RestMethod -Uri "$API_BASE/api/v1/features/compute?symbol=$SYMBOL&timeframe=$TIMEFRAME" -Method Post -TimeoutSec 120 -ErrorAction Stop
    $features = $result.features_computed
    Write-Host "✓ Computed $features feature vectors" -ForegroundColor Green
} catch {
    Write-Host "✗ Feature computation failed: $_" -ForegroundColor Red
    exit 1
}

Write-Host ""
Write-Host "[4/5] Training ML models..." -ForegroundColor Yellow
try {
    $body = @{
        symbol = $SYMBOL
        timeframe = $TIMEFRAME
        model_types = @("xgboost", "lightgbm")
        test_size = 0.2
    } | ConvertTo-Json
    
    $result = Invoke-RestMethod -Uri "$API_BASE/api/v1/ml/train" -Method Post -ContentType "application/json" -Body $body -TimeoutSec 180 -ErrorAction Stop
    $trained = $result.models_trained
    Write-Host "✓ Trained $trained models successfully" -ForegroundColor Green
} catch {
    Write-Host "✗ Model training failed: $_" -ForegroundColor Red
    exit 1
}

Write-Host ""
Write-Host "[5/5] Generating first prediction..." -ForegroundColor Yellow
try {
    $body = @{
        symbol = $SYMBOL
        timeframe = $TIMEFRAME
        model_type = "ensemble"
    } | ConvertTo-Json
    
    $result = Invoke-RestMethod -Uri "$API_BASE/api/v1/ml/predict" -Method Post -ContentType "application/json" -Body $body -TimeoutSec 60 -ErrorAction Stop
    
    if ($result.status -eq "predicted") {
        Write-Host "✓ Prediction generated!" -ForegroundColor Green
        Write-Host "  Signal: $($result.prediction.ToUpper())" -ForegroundColor Cyan
        Write-Host "  Confidence: $([Math]::Round($result.confidence * 100, 1))%" -ForegroundColor Cyan
    } else {
        Write-Host "⚠ Prediction pending: $($result.message)" -ForegroundColor Yellow
    }
} catch {
    Write-Host "✗ Prediction failed: $_" -ForegroundColor Red
}

Write-Host ""
Write-Host "=====================================" -ForegroundColor Cyan
Write-Host "✓ SYSTEM READY!" -ForegroundColor Green
Write-Host "=====================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "Open: http://localhost:3000/trading-assistant" -ForegroundColor Cyan
