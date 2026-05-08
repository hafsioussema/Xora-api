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
        self._session = _make_session()
        self.exchange = ccxt.binance({
            "apiKey": api_key or None,
            "secret": api_secret or None,
            "enableRateLimit": True,
            "timeout": 15000,
            # ccxt uses aiohttp internally — we inject our custom session
            # with ThreadedResolver to fix DNS issues on Windows
            "session": self._session,
        })

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.close()

    async def fetch_ohlcv(
        self,
        symbol: str = "HBAR/USDT",
        timeframe: str = "1h",
        limit: int = 100,
        _max_retries: int = 2,
    ) -> list[dict]:
        """
        Fetch OHLCV candles from the exchange.
        Returns a list of candle dicts ready for MongoDB insertion.

        Raises on failure so the caller (DataCollectorService) can feed
        the error into the circuit breaker.  Retries transient network
        errors up to ``_max_retries`` times with exponential back-off.
        """
        import asyncio as _asyncio

        last_exc: Exception | None = None
        for attempt in range(_max_retries + 1):
            try:
                logger.info(
                    "Fetching %d %s candles for %s (attempt %d/%d)",
                    limit, timeframe, symbol, attempt + 1, _max_retries + 1,
                )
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

                logger.info("Got %d candles for %s", len(candles), symbol)
                return candles

            except ccxt.NetworkError as exc:
                last_exc = exc
                logger.warning(
                    "Network error fetching %s (attempt %d/%d): %s",
                    symbol, attempt + 1, _max_retries + 1, exc,
                )
                if attempt < _max_retries:
                    await _asyncio.sleep(2 ** attempt)  # 1s, 2s back-off
                    continue
            except ccxt.ExchangeError as exc:
                # Exchange errors (e.g. bad symbol) are not retryable
                logger.error("Exchange error fetching %s: %s", symbol, exc)
                raise
            except Exception as exc:
                last_exc = exc
                logger.error(
                    "Unexpected error fetching %s (attempt %d/%d): %s",
                    symbol, attempt + 1, _max_retries + 1, exc, exc_info=True,
                )
                if attempt < _max_retries:
                    await _asyncio.sleep(2 ** attempt)
                    continue

        # All retries exhausted — raise so circuit breaker registers the failure
        raise last_exc  # type: ignore[misc]

    async def close(self):
        """Close the exchange connection and its underlying aiohttp session."""
        try:
            await self.exchange.close()
        except Exception:
            pass
        # ccxt doesn't close injected sessions — close ours explicitly
        try:
            if self._session and not self._session.closed:
                await self._session.close()
        except Exception:
            pass
