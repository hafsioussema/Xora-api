#!/usr/bin/env python3
"""Quick test for market data endpoint."""
import requests

r = requests.get('http://localhost:8001/api/v1/data/market/HBAR%2FUSDT', params={'limit': 3})
print('Market Data:')
print(f'  Status: {r.status_code}')
data = r.json()
print(f'  Type: {type(data)}')
print(f'  Count: {len(data)}')
if data:
    c = data[0]
    print(f'  First candle:')
    print(f'    timestamp: {c["timestamp"]}')
    print(f'    open: {c["open"]}')
    print(f'    close: {c["close"]}')
    print(f'    volume: {c["volume"]}')
