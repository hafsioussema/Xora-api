import requests

# Test with encoded symbol (as sent by frontend)
url = 'http://localhost:8001/api/v1/ml/predictions/HBAR%2FUSDT/latest?timeframe=1h'
r = requests.get(url)
print(f'Status: {r.status_code}')
data = r.json()
print(f'Keys: {list(data.keys())}')
if 'prediction' in data:
    print(f'Prediction: {data["prediction"]}')
    print(f'Confidence: {data["confidence"]}')
elif 'message' in data:
    print(f'Message: {data["message"]}')
