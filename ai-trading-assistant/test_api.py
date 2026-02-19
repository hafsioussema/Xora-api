#!/usr/bin/env python3
"""Test API endpoints."""
import requests

BASE = "http://localhost:8001"

print("=" * 60)
print("Testing Predictions API")
print("=" * 60)

# Test 1: List all predictions
print("\n1. GET /api/v1/ml/predictions/HBAR%2FUSDT")
r = requests.get(f"{BASE}/api/v1/ml/predictions/HBAR%2FUSDT", params={"limit": 5})
print(f"   Status: {r.status_code}")
data = r.json()
print(f"   Type: {type(data)}")
print(f"   Count: {len(data) if isinstance(data, list) else 'N/A'}")
if data:
    print(f"   First: {data[0] if isinstance(data, list) else data}")

# Test 2: Get latest prediction
print("\n2. GET /api/v1/ml/predictions/HBAR%2FUSDT/latest")
r = requests.get(f"{BASE}/api/v1/ml/predictions/HBAR%2FUSDT/latest")
print(f"   Status: {r.status_code}")
data = r.json()
print(f"   Type: {type(data)}")
if isinstance(data, dict):
    print(f"   Prediction: {data.get('prediction')}")
    print(f"   Confidence: {data.get('confidence')}")
else:
    print(f"   Data: {data}")

# Test 3: Try without URL encoding
print("\n3. GET /api/v1/ml/predictions/HBAR/USDT/latest (no encoding)")
r = requests.get(f"{BASE}/api/v1/ml/predictions/HBAR/USDT/latest")
print(f"   Status: {r.status_code}")
data = r.json()
print(f"   Type: {type(data)}")
print(f"   Data: {data}")

print("\n" + "=" * 60)
