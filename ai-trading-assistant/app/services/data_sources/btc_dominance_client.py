"""
BTC dominance client using CoinGecko global market stats.
"""
import logging
from datetime import datetime, timezone

import httpx

logger = logging.getLogger(__name__)

COINGECKO_GLOBAL_URL = "https://api.coingecko.com/api/v3/global"


class BtcDominanceClient:
    """Async client for BTC dominance."""

    def __init__(self):
        self.client = httpx.AsyncClient(timeout=10.0)

    async def fetch_current(self) -> dict | None:
        try:
            logger.info("🟠 Fetching BTC dominance")
            resp = await self.client.get(COINGECKO_GLOBAL_URL)
            resp.raise_for_status()
            data = resp.json().get("data", {})
            market_cap_percentage = data.get("market_cap_percentage", {}) or {}

            btc = float(market_cap_percentage.get("btc", 0.0) or 0.0)
            eth = float(market_cap_percentage.get("eth", 0.0) or 0.0)
            total_market_cap = float((data.get("total_market_cap") or {}).get("usd", 0.0) or 0.0)

            return {
                "timestamp": datetime.now(timezone.utc),
                "symbol": "BTC",
                "source": "coingecko",
                "signal_type": "btc_dominance",
                "value": round(btc, 4),
                "unit": "pct",
                "metadata": {
                    "eth_dominance_pct": round(eth, 4),
                    "total_market_cap_usd": round(total_market_cap, 2),
                },
            }
        except Exception as exc:
            logger.error("  ❌ BTC dominance fetch failed: %s", exc)
            return None

    async def close(self):
        await self.client.aclose()