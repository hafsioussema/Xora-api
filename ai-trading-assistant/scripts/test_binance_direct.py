"""End-to-end test: does the fixed MarketClient now return candles?"""
import asyncio
import sys
sys.path.insert(0, ".")

from app.services.data_sources.market_client import MarketClient

async def main():
    print("=" * 60)
    print("Testing FIXED MarketClient with ThreadedResolver")
    print("=" * 60)
    
    client = MarketClient(
        api_key="1sKijGp6QVSO4rhy1tbK1A7MmeN6HmBSMm7DCt3DSDQGr20rNKfEsGMD61Lpt0Nk",
        api_secret="U8rB4EGE1MfTg0InQbvHVIxLSKQj9P5XWmTRNdFtEQGc7cBMYogXvleIF4UEC3ol",
    )
    
    candles = await client.fetch_ohlcv("HBAR/USDT", "1h", limit=5)
    
    print(f"\n📊 Candles received: {len(candles)}")
    if candles:
        print(f"✅ First candle: {candles[0]['timestamp']} → close={candles[0]['close']}")
        print(f"✅ Last  candle: {candles[-1]['timestamp']} → close={candles[-1]['close']}")
        print(f"✅ Source: {candles[0]['source']}")
    else:
        print("❌ STILL NO CANDLES — fix did not work!")
    
    await client.close()

asyncio.run(main())
