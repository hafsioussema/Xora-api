"""
Market data client using ccxt.
Fetches OHLCV candles from Binance (or any ccxt-supported exchange).
"""
import logging
from datetime import datetime, timezone
import ccxt.async_support as ccxt

logger = logging.getLogger(__name__)


class MarketClient:
    """Async OHLCV candle fetcher via ccxt."""

    def __init__(self, api_key: str = "", api_secret: str = ""):
        self.exchange = ccxt.binance({
            "apiKey": api_key or None,
            "secret": api_secret or None,
            "enableRateLimit": True,
        })

    async def fetch_ohlcv(
        self,
        symbol: str = "HBAR/USDT",
        timeframe: str = "1h",
        limit: int = 100,
    ) -> list[dict]:
        """
        Fetch OHLCV candles from the exchange.
        Returns a list of candle dicts ready for MongoDB insertion.
        """
        try:
            logger.info("📈 Fetching %d %s candles for %s", limit, timeframe, symbol)
            raw = await self.exchange.fetch_ohlcv(symbol, timeframe, limit=limit)

            candles = []
            for row in raw:
                # ccxt returns [timestamp_ms, open, high, low, close, volume]
                candles.append({
                    "timestamp": datetime.fromtimestamp(row[0] / 1000, tz=timezone.utc),
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "open": float(row[1]),
                    "high": float(row[2]),
                    "low": float(row[3]),
                    "close": float(row[4]),
                    "volume": float(row[5]),
                    "source": "binance",
                })

            logger.info("  ✅ Got %d candles for %s", len(candles), symbol)
            return candles

        except ccxt.NetworkError as exc:
            logger.error("  ❌ Market data network error (timeout/conn): %s", exc)
            return []
        except ccxt.ExchangeError as exc:
            logger.error("  ❌ Market data exchange error (API/auth): %s", exc)
            return []
        except Exception as exc:
            logger.error("  ❌ Market data unexpected error: %s", exc)
            return []

    async def close(self):
        """Close the exchange connection."""
        await self.exchange.close()
