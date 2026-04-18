"""
BTC dominance data client.
Fetches BTC market-cap dominance from CoinGecko.
"""
import structlog
from datetime import datetime, timezone

import httpx

logger = structlog.get_logger(__name__)

COINGECKO_GLOBAL_URL = "https://api.coingecko.com/api/v3/global"


class BtcDominanceClient:
    """Async client for BTC dominance external signal."""

    def __init__(self):
        self.client = httpx.AsyncClient(timeout=10.0)

    async def fetch_current(self) -> dict | None:
        """Fetch current BTC dominance and return a normalized signal document."""
        try:
            resp = await self.client.get(COINGECKO_GLOBAL_URL)
            resp.raise_for_status()
            payload = resp.json() or {}

            market_cap_pct = (payload.get("data") or {}).get("market_cap_percentage") or {}
            btc_dominance = market_cap_pct.get("btc")
            if btc_dominance is None:
                return None

            return {
                "timestamp": datetime.now(timezone.utc),
                "symbol": "BTC",
                "source": "coingecko",
                "signal_type": "btc_dominance",
                "value": float(btc_dominance),
                "unit": "percent",
            }
        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error("BTC dominance fetch failed: %s", exc)
            return None

    async def close(self):
        await self.client.aclose()
