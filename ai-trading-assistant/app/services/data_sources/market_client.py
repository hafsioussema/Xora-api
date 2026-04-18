"""
Market data client using ccxt.
Fetches OHLCV candles from Binance (or any ccxt-supported exchange).

FIX: Uses aiohttp ThreadedResolver to bypass broken aiodns/pycares
DNS resolution on Windows. Without this, all API calls fail with
"Could not contact DNS servers".
"""
import structlog
from datetime import datetime, timezone

import aiohttp
from aiohttp.resolver import ThreadedResolver
import ccxt.async_support as ccxt

logger = structlog.get_logger(__name__)


def _make_session() -> aiohttp.ClientSession:
    """Create an aiohttp session with ThreadedResolver (system DNS)."""
    resolver = ThreadedResolver()
    connector = aiohttp.TCPConnector(resolver=resolver, ssl=True)
    return aiohttp.ClientSession(connector=connector)


class MarketClient:
    """Async OHLCV candle fetcher via ccxt."""

    def __init__(self, api_key: str = "", api_secret: str = ""):
        self.exchange = ccxt.binance({
            "apiKey": api_key or None,
            "secret": api_secret or None,
            "enableRateLimit": True,
            "timeout": 15000,
            # ccxt uses aiohttp internally — we inject our custom session
            # with ThreadedResolver to fix DNS issues on Windows
            "session": _make_session(),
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
            logger.info(" Fetching %d %s candles for %s", limit, timeframe, symbol)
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

            logger.info("   Got %d candles for %s", len(candles), symbol)
            return candles

        except ccxt.NetworkError as exc:
            logger.error("   Network error fetching %s: %s", symbol, exc)
            return []
        except ccxt.ExchangeError as exc:
            logger.error("   Exchange error fetching %s: %s", symbol, exc)
            return []
        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error("   Unexpected error fetching %s: %s", symbol, exc, exc_info=True)
            return []

    async def close(self):
        """Close the exchange connection."""
        await self.exchange.close()
