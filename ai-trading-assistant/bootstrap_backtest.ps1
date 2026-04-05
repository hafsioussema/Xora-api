$API = "http://localhost:8001"
$SYMBOL = "HBAR/USDT"
$TIMEFRAME = "1h"

Write-Host "Backtest Bootstrap - Full Data Pipeline" -ForegroundColor Cyan
Write-Host "==========================================" -ForegroundColor Cyan

# Step 1
Write-Host "[1/5] Collecting market data..." -ForegroundColor Yellow
try {
    $res = Invoke-WebRequest -Uri "$API/api/v1/data/collect/market?symbol=$SYMBOL`&timeframe=$TIMEFRAME`&limit=200" -Method Post -TimeoutSec 60 -ErrorAction Stop
    Write-Host "✓ Market data collected" -ForegroundColor Green
} catch {
    Write-Host "✗ Failed: $_" -ForegroundColor Red
    exit 1
}

# Step 2
Write-Host "[2/5] Computing ML features..." -ForegroundColor Yellow
try {
    $res = Invoke-WebRequest -Uri "$API/api/v1/features/compute?symbol=$SYMBOL`&timeframe=$TIMEFRAME" -Method Post -TimeoutSec 120 -ErrorAction Stop
    Write-Host "✓ Features computed" -ForegroundColor Green
} catch {
    Write-Host "✗ Failed: $_" -ForegroundColor Red
    exit 1
}

# Step 3
Write-Host "[3/5] Training models..." -ForegroundColor Yellow
try {
    $jsonBody = '{"symbol":"' + $SYMBOL + '","timeframe":"' + $TIMEFRAME + '","model_types":["xgboost","lightgbm"],"test_size":0.2}'
    $res = Invoke-WebRequest -Uri "$API/api/v1/ml/train" -Method Post -ContentType "application/json" -Body $jsonBody -TimeoutSec 180 -ErrorAction Stop
    Write-Host "✓ Models trained" -ForegroundColor Green
} catch {
    Write-Host "✗ Failed: $_" -ForegroundColor Red
    exit 1
}

# Step 4
Write-Host "[4/5] Running backtest..." -ForegroundColor Yellow
try {
    $jsonBody = '{"strategy_name":"ml_prediction","symbol":"' + $SYMBOL + '","timeframe":"' + $TIMEFRAME + '","walk_forward":true}'
    $res = Invoke-WebRequest -Uri "$API/api/v1/backtest/run" -Method Post -ContentType "application/json" -Body $jsonBody -TimeoutSec 60 -ErrorAction Stop
    Write-Host "✓ Backtest executed" -ForegroundColor Green
} catch {
    Write-Host "✗ Failed: $_" -ForegroundColor Red
    exit 1
}

# Step 5
Write-Host "[5/5] Fetching results..." -ForegroundColor Yellow
try {
    $res = Invoke-WebRequest -Uri "$API/api/v1/backtest/results?limit=10" -Method Get -TimeoutSec 30 -ErrorAction Stop
    $data = $res.Content | ConvertFrom-Json
    Write-Host "✓ Found results" -ForegroundColor Green
} catch {
    Write-Host "✗ Failed: $_" -ForegroundColor Red
    exit 1
}

Write-Host "==========================================" -ForegroundColor Cyan
Write-Host "✓ Backtest Pipeline Complete!" -ForegroundColor Green
Write-Host "==========================================" -ForegroundColor Cyan
